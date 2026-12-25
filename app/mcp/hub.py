"""The tool servers of everybody who uses this Podium: what each person wants, and the connections to them.

Nobody waits for a server. A change is written down first, and the connection follows in the background.
"""

import asyncio
import json
import math
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx2
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.config import settings
from app.db import new_id
from app.errors import Problem, invalid, not_found
from app.mcp import programs, tools
from app.mcp.paste import check_address
from app.mcp.programs import Unusable
from app.models import LOCAL_USER, McpServer
from app.services.encryption import UnreadableSecret, decrypt, encrypt
from app.tools.base import ToolFailed

if TYPE_CHECKING:
    from app.mcp.connection import Connection, Spec
    from app.mcp.sign_in import SignIns
    from app.runtime import Runtime

MOST = 30  # servers of one person
QUIET = 600  # seconds after which hosted Podium closes the connections of somebody who left
ROUND = 60  # seconds between two looks for them
KMS_LIMIT = 4_096  # bytes
HEADER_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")

NO_PROGRAMS = "Only a Podium on your own computer can start programs. Use a server with an address here."
ONLY_HTTPS = "Podium on the web only connects to addresses that begin with https://."
CONFIRM = "Podium starts this program after you have confirmed the command."
CHANGED_MEANWHILE = "This server was changed in another window. Look at it again, then repeat your change."
CONFIRM_AGAIN = "The command changed. Podium starts it after you have confirmed it again."
REMOVED = "The person has removed this server or turned it off."
UNREADABLE = "The variables or headers of this server can no longer be read. Enter them again."

SECRETS = {"env": ("env_cipher", "env_names"), "headers": ("headers_cipher", "header_names")}  # column, option
TARGET = ("command", "args", "cwd", "url")  # which server it is
GIVEN = ("url", "env_cipher", "headers_cipher")  # what new values are added to
USED = ("enabled", "approved", "env_cipher", "headers_cipher", *TARGET)  # what a connection is made from


@dataclass(frozen=True, slots=True)
class Look:
    """How a server is doing. While it is not ready, what it offered last time stands in."""

    state: str  # off, starting, ready, needs_ok, sign_in or failed
    message: str | None
    title: str | None  # what it calls itself
    version: str | None
    protocol: str | None
    tools: list[dict]  # see tools.entry
    resources: list[dict]
    prompts: list[dict]
    log: list[str]


class Hub:
    def __init__(self, runtime: "Runtime") -> None:
        self._runtime = runtime
        self._connections: dict[tuple[str, uuid.UUID], Connection] = {}  # by person and server
        self._active: dict[str, float] = {}  # when each person was here last, only when hosted
        self._sign_ins: SignIns | None = None
        self._closed = False

    async def start(self) -> None:
        """Returns at once. Your own Podium connects to all servers, a hosted one waits for its people."""
        if settings.hosted:
            self._runtime.jobs.every(ROUND, self._close_quiet)
        else:
            self._runtime.jobs.soon(self._open(LOCAL_USER))

    async def close(self) -> None:
        """Returns when no program is left."""
        self._closed = True
        await asyncio.gather(*(connection.stop() for connection in self._connections.values()))

    def touch(self, user_id: str) -> None:
        """Somebody is here. Hosted Podium keeps their connections open until they have been quiet for a while."""
        if settings.hosted:
            if user_id not in self._active:
                self._runtime.jobs.soon(self._open(user_id))
            self._active[user_id] = time.monotonic()

    # ---- what a person has ----

    async def servers(self, user_id: str) -> list[McpServer]:
        self.touch(user_id)
        async with self._runtime.db.read() as session:
            query = select(McpServer).where(McpServer.user_id == user_id)
            return list(await session.scalars(query.order_by(McpServer.created_at, McpServer.name)))

    async def server(self, user_id: str, server_id: uuid.UUID) -> McpServer:
        self.touch(user_id)
        async with self._runtime.db.read() as session:
            return await _mine(session, user_id, server_id, to_change=False)

    def look(self, server: McpServer) -> Look:
        connection = self._connections.get((server.user_id, server.id))
        state, message = _held_back(server) or ("starting", None)
        if state == "starting" and connection:
            state, message = connection.state, connection.message
        ready = connection if state == "ready" else None
        return Look(
            state=state,
            message=message,
            title=ready.title if ready else server.options.get("title"),
            version=ready.version if ready else server.options.get("version"),
            protocol=ready.protocol if ready else server.protocol,
            tools=[tools.entry(tool, ready.target) for tool in ready.tools] if ready else server.tools,
            resources=ready.resources if ready else [],
            prompts=ready.prompts if ready else [],
            log=connection.log.lines if connection else [],
        )

    async def add(self, me: Identity, wanted: dict, confirmed: bool) -> McpServer:
        """`wanted` as in NewServer. `confirmed` means that the person saw the command and agreed to it."""
        if me.guest:
            raise Problem(403, "guests_cannot", "Guests cannot add tool servers. Sign in to use your own.")
        server = McpServer(id=new_id(), user_id=me.user_id, enabled=True, args=[], options={}, rules={}, tools=[])
        columns, names = await _entered(server, wanted)
        _put(server, columns, names, confirmed)
        async with self._saving(server) as session:
            count = select(func.count()).select_from(McpServer).where(McpServer.user_id == me.user_id)
            if await session.scalar(count) >= MOST:
                raise Problem(409, "too_many", f"You have {MOST} servers. Remove one before you add another.")
            session.add(server)
        await self._follow(server)
        return server

    async def change(self, user_id: str, server_id: uuid.UUID, wanted: dict, confirmed: str | None) -> McpServer:
        """`wanted` as in ServerChanges, only what was sent. With `confirmed` the person agrees to the command as
        it is afterwards. It is the `fingerprint` of the server they were looking at."""
        old = await self.server(user_id, server_id)
        columns, names = await _entered(old, wanted)
        async with self._saving(old, columns.get("name")) as session:
            server = await _mine(session, user_id, server_id)
            if _values(server, GIVEN) != _values(old, GIVEN) or confirmed not in (None, fingerprint(server)):
                raise Problem(409, "changed_meanwhile", CHANGED_MEANWHILE)
            before = _values(server, USED)
            _put(server, columns, names, bool(confirmed))
            server.rules = self._with_rules(server, wanted.get("rules") or {})
        if connection := self._connections.get((user_id, server_id)):
            connection.name = server.name
        if _values(server, USED) != before:
            await self._follow(server)
        if old.url and old.url != server.url:
            self._runtime.jobs.soon(self._forget_sign_in(old))
        return server

    async def remove(self, user_id: str, server_id: uuid.UUID) -> None:
        async with self._runtime.db.write() as session:
            server = await _mine(session, user_id, server_id)
            await session.delete(server)
        if connection := self._connections.get((user_id, server_id)):
            connection.restart()  # and finds nothing to connect to
        if server.url:
            self._runtime.jobs.soon(self._forget_sign_in(server))

    async def restart(self, user_id: str, server_id: uuid.UUID) -> McpServer:
        server = await self.server(user_id, server_id)
        await self._follow(server)
        return server

    async def allow(self, user_id: str, server_id: uuid.UUID, tool: dict) -> None:
        """Never ask again before this tool runs, as long as it and its server stay what they are in this `entry`."""
        async with self._runtime.db.write() as session:
            server = await _mine(session, user_id, server_id)
            server.rules = tools.with_rule(server.rules, tool, "allow")

    def _with_rules(self, server: McpServer, wanted: dict[str, tools.Rule]) -> dict:
        known = {tool["name"]: tool for tool in self.look(server).tools} if wanted else {}
        rules = server.rules
        for name, rule in wanted.items():
            if name not in known:
                raise invalid(f"{server.name} has no tool named {name}.")
            rules = tools.with_rule(rules, known[name], rule)
        return rules

    @asynccontextmanager
    async def _saving(self, server: McpServer, name: str | None = None) -> AsyncIterator[AsyncSession]:
        name = name or server.name
        try:
            async with self._runtime.db.write() as session:
                yield session
        except IntegrityError as error:
            message = f"You already have a server named {name}. Choose another name."
            raise Problem(409, "name_taken", message) from error

    # ---- for a reply ----

    async def ready(self, user_id: str) -> list[tuple[McpServer, list[dict]]]:
        """The servers that can be used right now, and the definitions of their tools. Waits for none of them."""
        self.touch(user_id)
        if not any(owner == user_id for owner, _ in self._connections):
            return []
        found = []
        for server in await self.servers(user_id):
            connection = self._connections.get((user_id, server.id))
            if connection and connection.state == "ready" and not _held_back(server):
                found.append((server, connection.tools))
        return found

    async def rule(self, user_id: str, server_id: uuid.UUID, tool: dict) -> tools.Rule:
        """What the person wants right now for the tool in this `entry`."""
        try:
            server = await self.server(user_id, server_id)
        except Problem as error:
            raise ToolFailed(REMOVED) from error
        return tools.rule_of(server.rules, tool)[0]

    async def call(
        self, user_id: str, server_id: uuid.UUID, tool: dict, arguments: dict, progress: Callable[[str], None]
    ) -> dict:
        """The result as the server gave it. Raises ToolFailed, also when the tool is not what this `entry` says."""
        self.touch(user_id)
        if (user_id, server_id) not in self._connections:
            await self._open(user_id)  # hosted Podium closed it in a quiet moment
        connection = self._connections.get((user_id, server_id))
        if connection is None:
            raise ToolFailed(REMOVED)
        await connection.ready()
        offered = (tools.entry(known, connection.target) for known in connection.tools if known["name"] == tool["name"])
        now = next(offered, None)
        if now is None or now["version"] != tool["version"]:
            text = f"{connection.name} changed this tool in the meantime, so it did not run."
            raise ToolFailed(f"{text} The person can look at it in the settings.")
        return await connection.call(tool["name"], arguments, progress)

    # ---- signing in ----

    async def begin_sign_in(
        self, user_id: str, server_id: uuid.UUID, origin: str, client: tuple[str, str | None] | None
    ) -> str:
        """The address where the person signs in. See SignIns.begin."""
        server = await self.server(user_id, server_id)
        if not server.url:
            raise invalid("This server is a program, so there is nothing to sign in to.")
        if _has_key(server.options.get("header_names", [])):
            raise invalid("This server gets a key in its Authorization header. Remove the header to sign in instead.")
        connection = self._connections.get((user_id, server_id))
        sign_ins = await self._load()
        return await sign_ins.begin(server, connection.challenge if connection else None, origin, client)

    async def finish_sign_in(self, user_id: str, address: str) -> McpServer:
        """Takes the address the browser came back to."""
        sign_ins = await self._load()
        server_id, url, repeated = await sign_ins.finish(user_id, address)
        try:
            server = await self.server(user_id, server_id)
            if server.url != url:
                message = "The address of this server changed. Begin again in the settings."
                raise Problem(409, "sign_in_failed", message)
        except Problem:  # nobody would find these tokens again
            await sign_ins.forget(McpServer(id=server_id, user_id=user_id, url=url))
            raise
        if repeated:  # the person has reloaded the page
            return server
        return await self._note_sign_in(user_id, server_id, True)

    async def sign_out(self, user_id: str, server_id: uuid.UUID) -> McpServer:
        server = await self.server(user_id, server_id)
        if server.url:
            await (await self._load()).forget(server)
        return await self._note_sign_in(user_id, server_id, False)

    async def _note_sign_in(self, user_id: str, server_id: uuid.UUID, signed_in: bool) -> McpServer:
        async with self._runtime.db.write() as session:
            server = await _mine(session, user_id, server_id)
            server.options = server.options | {"signed_in": signed_in}
        await self._follow(server)
        return server

    async def _forget_sign_in(self, server: McpServer) -> None:
        sign_ins = await self._load()
        await sign_ins.forget_client(server)
        await sign_ins.forget(server)

    # ---- connections ----

    async def _load(self) -> "SignIns":
        """The library takes a third of a second to load, so that happens in a thread, and only when it is needed."""
        library = await asyncio.to_thread(import_module, "app.mcp.sign_in")  # brings connection.py with it
        self._sign_ins = self._sign_ins or library.SignIns(self._runtime.db)
        return self._sign_ins

    async def _open(self, user_id: str) -> None:
        """Connects to everything of a person that is not connected yet."""
        for server in await self.servers(user_id):
            if (user_id, server.id) not in self._connections and not _held_back(server):
                await self._load()
                self._connect(server)

    async def _follow(self, server: McpServer) -> None:
        """Begins anew with what is written down now."""
        if connection := self._connections.get((server.user_id, server.id)):
            connection.restart()
        elif not _held_back(server):
            await self._load()
            self._connect(server)

    def _connect(self, server: McpServer) -> None:
        """Without a pause between looking and connecting, so that a server is never connected twice."""
        from app.mcp.connection import Connection

        key = server.user_id, server.id
        if self._closed or key in self._connections:
            return
        connection = Connection(server.name, partial(self._spec, server.id), partial(self._changed, server.id))
        self._connections[key] = connection
        connection.start()

    async def _spec(self, server_id: uuid.UUID) -> "Spec | None":
        """What to connect to, read anew for every attempt. This is the only way to a command that gets started,
        so this is where it counts that the person agreed to it."""
        from app.mcp.connection import Spec

        async with self._runtime.db.read() as session:
            server = await session.get(McpServer, server_id)
        if server is None or _held_back(server):
            return None
        if server.command:
            env = await _opened(server.env_cipher)
            return Spec(
                server.command, server.args, env, server.cwd, protocol=server.protocol, target=tools.target_of(server)
            )
        headers = await _opened(server.headers_cipher)
        auth = None if _has_key(headers) else (await self._load()).auth(server)
        return Spec(
            url=server.url, headers=headers, auth=auth, protocol=server.protocol, target=tools.target_of(server)
        )

    def _changed(self, server_id: uuid.UUID, connection: "Connection") -> None:
        if connection.state == "ready":
            self._runtime.jobs.soon(self._remember(server_id, connection))

    async def _remember(self, server_id: uuid.UUID, connection: "Connection") -> None:
        """What the settings show while the server is off, and how to greet it next time."""
        entries = [tools.entry(tool, connection.target) for tool in connection.tools]
        about = {"title": connection.title, "version": connection.version}
        async with self._runtime.db.write() as session:
            server = await session.get(McpServer, server_id, with_for_update=True)
            if server and connection.state == "ready":
                server.protocol, server.tools = connection.protocol, entries
                server.options = server.options | about

    async def _close_quiet(self) -> None:
        for user_id, seen in list(self._active.items()):
            if time.monotonic() - seen > QUIET:
                del self._active[user_id]
                # All at once, so that somebody who comes back in the meantime gets new ones for all of them.
                quiet = [self._connections.pop(key) for key in list(self._connections) if key[0] == user_id]
                await asyncio.gather(*(connection.stop() for connection in quiet))


# ---- one server ----


async def _mine(session: AsyncSession, user_id: str, server_id: uuid.UUID, to_change: bool = True) -> McpServer:
    server = await session.get(McpServer, server_id, with_for_update=to_change)
    if server is None or server.user_id != user_id:
        raise not_found("tool server")
    return server


def _values(server: McpServer, names: tuple[str, ...]) -> list:
    return [getattr(server, name) for name in names]


def _held_back(server: McpServer) -> tuple[str, str | None] | None:
    """The state of a server that Podium must not connect to, and why."""
    if not server.enabled:
        return "off", None
    if settings.hosted and server.command:
        return "failed", NO_PROGRAMS
    if settings.hosted and urlsplit(server.url).scheme != "https":
        return "failed", ONLY_HTTPS
    if server.command and server.approved != fingerprint(server):
        return "needs_ok", CONFIRM_AGAIN if server.approved else CONFIRM
    return None


def fingerprint(server: McpServer) -> str:
    """Stands for exactly what the person has to agree to before a program starts."""
    return programs.fingerprint(server.command, server.args, server.options.get("env_names", []), server.cwd)


def _has_key(headers: dict | list) -> bool:
    return any(name.lower() == "authorization" for name in headers)


# ---- what a person entered ----


async def _entered(server: McpServer, wanted: dict) -> tuple[dict, dict]:
    """What to store for it: columns, and the names of variables and headers. `server` is as it was before.

    A server is a program or an address, so choosing one clears what belonged to the other.
    """
    if wanted.get("command") and wanted.get("url"):
        raise invalid("A server has either a command or an address, not both.")
    if wanted.get("url"):
        wanted = wanted | {"command": None, "args": [], "cwd": None, "env": None}
        _refuse_to_tell_another(server, wanted)
    elif wanted.get("command"):
        wanted = wanted | {"url": None, "headers": None}
    columns = {name: wanted[name] for name in ("name", "enabled", *TARGET) if name in wanted}
    names = {}
    for what, (column, option) in SECRETS.items():
        if what in wanted:
            _check_values(what, wanted[what] or {})
            values = await _merged(getattr(server, column), wanted[what])
            columns[column] = await _sealed(values)
            names[option] = sorted(values)
    return columns, names


def _put(server: McpServer, columns: dict, names: dict, confirmed: bool) -> None:
    before = _values(server, TARGET)
    for name, value in columns.items():
        setattr(server, name, value)
    server.options = server.options | names
    _check(server)
    if _values(server, TARGET) != before:  # what is known is about another server
        server.tools, server.protocol = [], None
        server.options = server.options | {"title": None, "version": None, "signed_in": False}
    if confirmed and server.command:
        server.approved = fingerprint(server)


def _check(server: McpServer) -> None:
    """Raises a Problem for what could never be connected."""
    if server.url:
        _check_url(server.url)
    elif not server.command:
        raise invalid("Enter a command or an address.")
    elif settings.hosted:
        raise invalid(NO_PROGRAMS)


def _check_values(what: str, values: dict[str, str | None]) -> None:
    """Raises a Problem for what a program or a request cannot carry."""
    for name, value in values.items():
        if what == "env" and (not name or "=" in name):
            raise invalid("A variable needs a name, and the name cannot have an equals sign in it.")
        if what == "headers" and not (HEADER_NAME.fullmatch(name) and _is_plain(value or "")):
            raise invalid("A header can only have plain letters, digits and signs, and its name no spaces.")


def _is_plain(value: str) -> bool:
    """A line break inside a value would begin another header."""
    return value.isascii() and value.isprintable()


def _check_url(address: str) -> None:
    try:
        check_address(address)
        port = httpx2.URL(address).port or 0
    except (ValueError, httpx2.InvalidURL):
        port = math.inf
    if port > 65_535:
        raise invalid("There is a mistake in this address. Copy it again from the server's own page.")
    if settings.hosted and urlsplit(address).scheme != "https":
        raise invalid(ONLY_HTTPS)


def _refuse_to_tell_another(server: McpServer, wanted: dict) -> None:
    """What was entered for one server is never sent to another without asking."""
    if not server.url or _origin(server.url) == _origin(wanted["url"]):
        return
    given = wanted.get("headers", {})
    kept = [name for name in server.options.get("header_names", []) if given is not None and name not in given]
    if kept:
        message = f"This is the address of another server. Enter the value of {', '.join(kept)} for it."
        raise Problem(422, "key_needed", message)


def _origin(address: str) -> tuple[str, str]:
    parts = urlsplit(address)
    return parts.scheme, parts.netloc.lower()


# ---- secrets ----


async def _merged(cipher: bytes | None, new: dict[str, str | None] | None) -> dict[str, str]:
    """Values are never shown, so only the changed ones are sent. None takes one away, or all of them."""
    if new is None:
        return {}
    try:
        old = await _opened(cipher)
    except Unusable:  # so they are being entered again
        old = {}
    return {name: value for name, value in (old | new).items() if value is not None}


async def _sealed(values: dict[str, str]) -> bytes | None:
    if not values:
        return None
    text = json.dumps(values)
    if settings.kms_key_id and len(text) > KMS_LIMIT:
        raise invalid("These values are too long to be stored here.")
    return await asyncio.to_thread(encrypt, text)


async def _opened(cipher: bytes | None) -> dict[str, str]:
    if cipher is None:
        return {}
    try:
        return json.loads(await asyncio.to_thread(decrypt, cipher))
    except UnreadableSecret as error:
        raise Unusable(UNREADABLE) from error
