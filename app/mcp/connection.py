"""One connection to a tool server: opened, kept fresh, and brought back when it breaks.

Only this module and sign_in.py use the client side of the `mcp` package. It takes a third of a second
to load, so the hub imports them when the first server is used.
"""

import asyncio
import json
import logging
import math
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio
import httpx2
from jsonschema import Draft202012Validator, SchemaError
from mcp import Client, ConnectionClosedError, MCPError, SessionNotFoundError, StdioServerParameters, stdio_client
from mcp.client.oauth import AuthorizationRequiredError, OAuthError, OAuthUnavailableError
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.client.subscriptions import ListenNotSupportedError, SubscriptionLost
from mcp.types import (
    PARSE_ERROR,
    Implementation,
    PromptListChangedNotification,
    ResourceListChangedNotification,
    ToolListChangedNotification,
)

from app.addresses import PrivateAddress, public_client
from app.config import settings
from app.mcp.programs import Log, Program, Unusable
from app.tools.base import ToolFailed

logger = logging.getLogger(__name__)
# The library logs session ids, addresses with keys in them, and lines of servers. The person's log gets none of it.
for name in ("mcp.client", "client"):
    logging.getLogger(name).setLevel(logging.CRITICAL)

CONNECT = 30  # seconds for everything until the tools are known
CALL = 60  # seconds a call may stay silent
PATIENCE = 10  # seconds a call waits for a server that is coming back
FIRST_PAUSE = 1  # seconds after the first failure. Each further one doubles it.
LONGEST_PAUSE = 60
STEADY = 60  # seconds after which a connection counts as good, so that the pauses begin small again
MAX_PAGES = 50
MAX_LIST = 2_000_000  # characters of all descriptions together. Every reply has to go through them.
MAX_PROGRESS = 200  # characters
MAX_ANSWER = 32 * 1024 * 1024  # bytes, enough for a few pictures

ME = Implementation(name="Podium", version=version("podium"))
CHANGES = (ToolListChangedNotification, PromptListChangedNotification, ResourceListChangedNotification)

TOO_MUCH = "This server describes more tools than Podium can take, so the last ones are left out."

State = Literal["starting", "ready", "sign_in", "failed", "off"]


@dataclass(frozen=True, slots=True)
class Spec:
    """A server as its owner described it: a command, or an address."""

    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    auth: httpx2.Auth | None = None  # adds the token of a sign-in to every request
    protocol: str | None = None  # the version it spoke last time
    target: str = ""  # which server this is, see tools.target_of


class Connection:
    """One task owns everything about a server, because what opened a connection also has to close it.

    Any other task may use the connection in between. Before every attempt `prepare` says what to connect
    to: None means nothing for now, and Unusable says what is wrong. `changed` is called after every new
    state and every new list of tools.
    """

    def __init__(
        self, name: str, prepare: Callable[[], Awaitable[Spec | None]], changed: Callable[["Connection"], None]
    ) -> None:
        self.name = name
        self.state: State = "starting"
        self.message: str | None = None
        self.challenge: Any = None  # what the server wants to be signed in for
        self.tools: list[dict] = []
        self.resources: list[dict] = []
        self.prompts: list[dict] = []
        self.protocol: str | None = None
        self.title: str | None = None
        self.version: str | None = None
        self.log = Log()
        self._prepare = prepare
        self._changed = changed
        self._spec = Spec()
        self._trusted = True  # whether the server still speaks the version it spoke last time
        self._client: Client | None = None
        self._status: int | None = None  # of the last answer over HTTP
        self._tried = asyncio.Event()  # set unless an attempt to connect is under way
        self._hurry = asyncio.Event()  # a call needs the server now
        self._lost = asyncio.Event()
        self._stale = asyncio.Event()  # the server said that a list changed
        self._life = anyio.CancelScope()
        self._round = anyio.CancelScope()  # from one restart to the next
        self._task: asyncio.Task | None = None

    # ---- for any task ----

    @property
    def target(self) -> str:
        """Which server the tools belong to."""
        return self._spec.target

    def start(self) -> None:
        """Connects without making anyone wait."""
        self._task = asyncio.create_task(self._own())

    def restart(self) -> None:
        """Begins anew with what `prepare` says now, once the old connection is closed. Nobody waits for that."""
        self._forget()
        self._round.cancel()

    async def stop(self) -> None:
        """Returns when the program and everything it started are gone."""
        self._life.cancel()  # cancelling the task instead would cut its cleaning up short
        if self._task:
            await asyncio.wait({self._task})

    async def call(self, tool: str, arguments: dict, progress: Callable[[str], None]) -> dict:
        """The result as the server gave it. Raises ToolFailed with what the model should know."""
        name = self.name
        client = await self.ready()
        try:
            with anyio.fail_after(CALL) as limit:

                async def report(done: float, total: float | None, message: str | None) -> None:
                    limit.deadline = anyio.current_time() + CALL
                    line = message or (f"{done:g} of {total:g}" if total else f"{done:g}")
                    progress(_clean(line)[:MAX_PROGRESS])

                result = await client.call_tool(tool, arguments, progress_callback=report)
        except TimeoutError:
            raise ToolFailed(f"{name} did not answer for {CALL} seconds. The call may have run.") from None
        except OAuthError as error:
            raise ToolFailed(self._refused(error)) from error
        except (ConnectionClosedError, SessionNotFoundError) as error:
            self._lose()
            if isinstance(error, SessionNotFoundError) or isinstance(error.__cause__, httpx2.ConnectError):
                raise ToolFailed(f"{name} could not be reached, so the call did not run.") from error
            raise ToolFailed(
                f"The connection to {name} was lost during the call. It may have run, so check before you repeat it."
            ) from error
        except (MCPError, ValueError) as error:
            if isinstance(error, MCPError) and error.code != PARSE_ERROR:
                raise ToolFailed(f"{name} refused the call: {_clean(error.message)}") from error
            text = (
                f"{name} gave an answer that Podium cannot read. The call may have run, so check before you repeat it."
            )
            raise ToolFailed(text) from None
        return _clean(result.model_dump(mode="json", by_alias=True, exclude_none=True))

    def _refused(self, error: OAuthError) -> str:
        """What a sign-in that did not work means for a call. The call itself never ran."""
        if isinstance(error, OAuthUnavailableError):
            return f"The sign-in of {self.name} does not answer, so the call did not run. Try again later."
        if error.reason == "insufficient_scope":  # only this tool needs more, and the others still work
            self.challenge = error.challenge
            self._become("ready", "One of the tools needs more access than you gave. Sign in again to use it.")
        else:
            self._lose()
            self._hurry.set()  # the next attempt finds out what the server wants
        return f"{self.name} wants the person to sign in again, in the settings."

    async def ready(self) -> Client:
        """Returns when calls are possible, or raises ToolFailed.

        Between two attempts this starts the next one, instead of waiting out the pause.
        """
        if self._client is None and self.state not in ("sign_in", "off"):
            if self._tried.is_set():
                self._tried.clear()
                self._hurry.set()
            with anyio.move_on_after(PATIENCE):
                await self._tried.wait()
        if self._client:
            return self._client
        raise ToolFailed(
            {
                "sign_in": f"{self.name} needs a sign-in. The person can do that in the settings.",
                "failed": f"{self.name} does not work at the moment. {self.message}",
                "off": f"The person has removed {self.name} or turned it off.",
            }.get(self.state, f"{self.name} is still starting. Try again in a moment.")
        )

    # ---- the owner ----

    async def _own(self) -> None:
        try:
            with self._life:
                while True:
                    self._forget()
                    with anyio.CancelScope() as self._round:
                        await self._keep_connected()
        finally:
            self.state, self._client = "off", None
            self._tried.set()

    def _forget(self) -> None:
        self._client, self._trusted, self.challenge = None, True, None
        self.tools, self.resources, self.prompts = [], [], []
        self._tried.clear()
        self._become("starting")

    async def _keep_connected(self) -> None:
        pauses = _Pauses(FIRST_PAUSE)
        while True:
            began = time.monotonic()
            await self._attempt()
            pause = pauses.after(time.monotonic() - began)
            with anyio.move_on_after(pause if self.state == "failed" else math.inf):  # else it is up to the person
                await self._hurry.wait()

    async def _attempt(self) -> None:
        """One connection, from the first try to its end. Afterwards the state says how it ended."""
        for event in (self._tried, self._hurry, self._lost, self._stale):
            event.clear()
        self._status = spec = failure = None
        try:
            if spec := await self._prepare():
                await self._open(spec)
        except* Exception as errors:  # the library wraps failures in groups
            failure = _first(errors)
        was_ready, self._client = self.state == "ready", None
        if not spec and not failure:
            self._become("off")
        elif isinstance(failure, AuthorizationRequiredError):
            self.challenge = failure.challenge
            self._become("sign_in", self._ask_for_sign_in(spec))
        elif failure and not was_ready:
            self._trusted = False  # it may have been updated since, so ask for its version again
            self._become("failed", self._explain(failure))
        elif spec.command:
            self._become("failed", "The program ended by itself. Podium starts it again.")
        else:
            self._become("failed", "The connection was lost. Podium connects again by itself.")
        if not was_ready:  # otherwise a call may already be waiting for the next attempt
            self._tried.set()

    async def _open(self, spec: Spec) -> None:
        """Connects, and stays until the connection is lost."""
        self._spec = spec
        self.log.hide([*spec.env.values(), *spec.headers.values()])
        known = spec.protocol if self._trusted else None
        client = Client(
            self._program(spec) if spec.command else self._address(spec),
            mode="legacy" if known and known < "2026" else "auto",  # some old servers never answer the newer greeting
            client_info=ME,
            message_handler=self._on_message,
            middleware=[self._mend],
            validate_tool_results=False,  # an answer is worth more than the server's own description of it
        )
        with anyio.fail_after(CONNECT) as limit:
            async with client:
                await self._list_tools(client)
                limit.deadline = math.inf
                info = client.server_info
                self.title, self.version = _clean([info.title or info.name, info.version] if info else [None, None])
                self.protocol, self._trusted = client.protocol_version, True
                self._client = client
                self._become("ready", self.message)
                self._tried.set()
                async with anyio.create_task_group() as tasks:
                    for work in (self._list_others, self._refresh, self._listen):
                        tasks.start_soon(work, client)
                    await self._lost.wait()
                    tasks.cancel_scope.cancel()

    def _lose(self) -> None:
        self._client = None
        self._lost.set()

    def _become(self, state: State, message: str | None = None) -> None:
        if state == "failed" and message != self.message:
            logger.warning("The tool server %s does not work: %s", self.name, message)
        self.state, self.message = state, message
        self._changed(self)

    # ---- the two ways to reach a server ----

    @asynccontextmanager
    async def _program(self, spec: Spec) -> AsyncIterator[tuple]:
        program = Program(spec.command, spec.args, spec.env, spec.cwd, self.log)
        start = StdioServerParameters(command=program.command, args=program.args, env=program.env, cwd=program.cwd)
        try:
            with program.stderr() as errors:
                async with stdio_client(start, errlog=errors) as (reading, writing), self._watched(reading) as watched:
                    yield watched, writing
        finally:
            with anyio.CancelScope(shield=True):
                await program.end()

    @asynccontextmanager
    async def _watched(self, reading) -> AsyncIterator:
        """Passes on what a program says, and notices when it has died. The library tells only the next call."""
        passing, watched = anyio.create_memory_object_stream(0)

        async def pass_on() -> None:
            with suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
                async with passing:
                    async for message in reading:
                        await passing.send(message)
            self._lose()

        async with anyio.create_task_group() as tasks:
            tasks.start_soon(pass_on)
            yield watched
            tasks.cancel_scope.cancel()

    @asynccontextmanager
    async def _address(self, spec: Spec) -> AsyncIterator[tuple]:
        url, auth, headers = spec.url, spec.auth, {"User-Agent": "Podium"} | spec.headers
        if urlsplit(url).path.endswith("/sse"):  # the way of 2024, which some servers still offer
            async with sse_client(
                url, headers, auth=auth, httpx_client_factory=self._http, max_sse_event_size=MAX_ANSWER
            ) as streams:
                yield streams
            return
        timeout = httpx2.Timeout(CONNECT, read=300)  # nothing for five minutes, not even a sign of life
        async with (
            self._http(headers=headers, auth=auth, timeout=timeout) as http,
            streamable_http_client(
                url, http_client=http, max_sse_event_size=MAX_ANSWER, keep_open_on_network_error=True
            ) as streams,
        ):
            yield streams

    def _http(self, **options) -> httpx2.AsyncClient:
        """The library keeps the status of a failed answer to itself, so it is noted here."""

        async def note(response: httpx2.Response) -> None:
            self._status = response.status_code
            _limit(response)

        client = http_client(**options)
        client.event_hooks["response"].append(note)
        return client

    # ---- what the server offers ----

    async def _list_tools(self, client: Client) -> None:
        self.message = None
        offers = client.server_capabilities.tools
        self.tools, all_of_them = await _pages(client.list_tools, "tools") if offers else ([], True)
        if not all_of_them:
            self.message = TOO_MUCH

    async def _list_others(self, client: Client) -> None:
        """Nothing depends on these, so a server that gets them wrong only has none."""
        can = client.server_capabilities
        with suppress(MCPError, OAuthError, ValueError):
            self.resources = (await _pages(client.list_resources, "resources"))[0] if can.resources else []
        with suppress(MCPError, OAuthError, ValueError):
            self.prompts = (await _pages(client.list_prompts, "prompts"))[0] if can.prompts else []

    async def _mend(self, message: Any, call_next: Callable[[Any], Awaitable[dict]]) -> dict:
        """The library refuses a whole list because of one tool with a broken description."""
        result = await call_next(message)
        if message.method != "tools/list":
            return result
        good, left_out = await asyncio.to_thread(mended, result.get("tools") or [])
        if left_out:
            self.message = f"Left out, because their descriptions are broken: {', '.join(left_out)}."
        return result | {"tools": good}

    async def _on_message(self, message: Any) -> None:
        if isinstance(message, CHANGES):
            self._stale.set()  # asking the server from here would block it

    async def _refresh(self, client: Client) -> None:
        while True:
            await self._stale.wait()
            await anyio.sleep(0.2)  # several changes in a row are one
            self._stale.clear()
            try:
                with anyio.fail_after(CONNECT):
                    await self._list_tools(client)
                    await self._list_others(client)
            except (ConnectionClosedError, SessionNotFoundError, OAuthError, TimeoutError):
                self._lose()
            except (MCPError, ValueError) as error:
                logger.warning("%s did not give its new list of tools: %s", self.name, type(error).__name__)
            self._become("ready", self.message)

    async def _listen(self, client: Client) -> None:
        """Servers since 2026 tell only those who ask to be told. Older ones use _on_message."""
        can = client.server_capabilities
        offers = {"tools": can.tools, "prompts": can.prompts, "resources": can.resources}
        wanted = {f"{kind}_list_changed": True for kind, offer in offers.items() if offer and offer.list_changed}
        if client.protocol_version < "2026" or not wanted:
            return
        pauses = _Pauses(5 * FIRST_PAUSE)
        while True:
            began = time.monotonic()
            try:
                async with client.listen(**wanted) as changes:
                    async for _ in changes:
                        self._stale.set()
            except ListenNotSupportedError:
                return
            except (SubscriptionLost, MCPError, OAuthError, TimeoutError):
                pass
            await anyio.sleep(pauses.after(time.monotonic() - began))
            self._stale.set()  # nobody repeats what was missed

    # ---- what went wrong ----

    def _ask_for_sign_in(self, spec: Spec) -> str:
        if spec.headers:
            return f"The server did not accept the value of {', '.join(spec.headers)}. Correct it, or sign in."
        return "Sign in to use this server. If you have a key for it, add it as a header instead."

    def _explain(self, error: BaseException) -> str:
        if isinstance(error, Unusable | PrivateAddress):
            return str(error)
        if isinstance(error, TimeoutError | httpx2.TimeoutException):
            return "It did not answer in time."
        if isinstance(error, OAuthError):
            return f"The sign-in did not work: {error}"
        if self._spec.command and isinstance(error, ConnectionClosedError):
            return "The program ended right after it started."
        if self._spec.url and isinstance(error, httpx2.HTTPError | MCPError):
            return self._explain_address(error)
        logger.error("The tool server %s could not be connected", self.name, exc_info=error)
        return "This server could not be connected. The log of Podium has the details."

    def _explain_address(self, error: httpx2.HTTPError | MCPError) -> str:
        if self.log.lines[-1:] != [str(error)]:
            self.log.add(str(error))  # the words of the library or the server, for those who can use them
        if isinstance(error, httpx2.RequestError):
            host = urlsplit(self._spec.url).hostname
            return f"Podium cannot reach {host}. Check the address, and that the server is running."
        match self._status:
            case 401 | 403 if self._spec.headers:
                return f"The server did not accept the key. Check the value of {', '.join(self._spec.headers)}."
            case 401 | 403:
                return "The server refuses access. It may need a key in a header."
            case 404 | 405 | 410:
                return "There is no tool server at this address. Check the address."
            case int(status) if status >= 400:
                return f"The server answers with an error ({status}). Podium tries again by itself."
        return "This address does not answer like a tool server. Check the address."


class _Pauses:
    """Each pause is twice as long as the one before, until something held for a while."""

    def __init__(self, first: float) -> None:
        self._first = self._next = first

    def after(self, held: float) -> float:
        """The next pause, when what just ended had `held` for so many seconds."""
        if held > STEADY:
            self._next = self._first
        pause, self._next = self._next, min(self._next * 2, max(LONGEST_PAUSE, self._first))
        return pause * random.uniform(1, 1.25)  # so that many servers do not start in step


def http_client(**options) -> httpx2.AsyncClient:
    """For servers and their sign-in. In hosted Podium anybody may enter an address, so it is checked."""
    if settings.hosted:
        return public_client(**options)
    direct = httpx2.AsyncHTTPTransport()  # a proxy is for the internet, not for this computer
    mounts = {f"all://{host}": direct for host in ("127.0.0.1", "localhost", "[::1]", "host.docker.internal")}
    return httpx2.AsyncClient(mounts=mounts, **options)


def _limit(response: httpx2.Response) -> None:
    """The library reads an answer into memory, however long it is. Only for events it has a limit of its own."""
    if response.headers.get("content-type", "").lower().startswith("text/event-stream"):
        return
    read = response.aiter_bytes

    async def read_some(chunk_size: int | None = None) -> AsyncIterator[bytes]:
        size = 0
        async for piece in read(chunk_size):
            size += len(piece)
            if size > MAX_ANSWER:
                raise httpx2.StreamError("The answer is too long.")
            yield piece

    response.aiter_bytes = read_some


async def _pages(fetch: Callable[..., Awaitable[Any]], kind: str) -> tuple[list[dict], bool]:
    """A list as plain data, each name once, and whether all of it had room.

    A server that never gets to the end does not keep Podium busy.
    """
    found, cursor, size = {}, None, 0
    for _ in range(MAX_PAGES):
        page = await fetch(cursor=cursor, cache_mode="refresh")
        for item in getattr(page, kind):
            known = _clean(item.model_dump(mode="json", by_alias=True, exclude_none=True))
            size += len(json.dumps(known))
            if size > MAX_LIST:
                return list(found.values()), False
            found.setdefault(known.get("uri") or known["name"], known)
        if page.next_cursor in (None, "", cursor):
            break
        cursor = page.next_cursor
    return list(found.values()), True


def _clean(value: Any) -> Any:
    """Without the character zero, which Postgres refuses. One in a title would keep a whole reply from being saved."""
    match value:
        case str():
            return value.replace("\0", "")
        case list():
            return [_clean(item) for item in value]
        case dict():
            return {_clean(name): _clean(item) for name, item in value.items()}
    return value


def mended(tools: list) -> tuple[list[dict], list[str]]:
    """The tools a model can be offered, and the names of those whose description is beyond repair.

    Many servers forget to say that the input is an object. A provider refuses the whole request when
    one description in it is not a valid schema. Tools that are only for a server's own panels are not
    for a model, so nobody hears of them.
    """
    good, left_out = [], []
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            left_out.append("a tool without a name")
            continue
        try:
            panel = (tool.get("_meta") or {}).get("ui") or {}
            schema = {**(tool.get("inputSchema") or {}), "type": "object"}
            Draft202012Validator.check_schema(schema)
            if "model" in panel.get("visibility", ["model"]):
                good.append(tool | {"inputSchema": schema})
        except (SchemaError, TypeError, AttributeError, RecursionError):
            left_out.append(tool["name"])
    return good, left_out


def _first(error: BaseException) -> BaseException:
    """What really happened, out of the groups and wrappers around it."""
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    if isinstance(error, ConnectionClosedError) and error.__cause__:
        error = error.__cause__
    return error
