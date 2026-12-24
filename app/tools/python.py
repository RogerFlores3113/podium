"""Running Python at E2B, in a small computer of its own that exists for one call."""

import asyncio
import importlib
import logging
import re
from base64 import b64decode
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from importlib.util import find_spec
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.errors import Problem
from app.models import Conversation, File
from app.providers.base import Image
from app.runtime import Runtime
from app.services import extract, files, keys
from app.tools.base import Tool, ToolContext, ToolFailed, ToolResult, ToolScope
from app.tools.files import names_of
from app.tools.web import ruled, text_of

logger = logging.getLogger(__name__)

PACKAGE = "e2b_code_interpreter"
SECONDS = 120  # for the code
SENDING = 240  # seconds for the files of the person on their way there
LIFETIME = 600  # seconds after which E2B removes a sandbox that Podium could not remove
FOLDER = "/home/user"  # where the code starts
MOST_FILES = 10
MOST_BYTES = 25_000_000  # of all files that one call made together, since they pass through memory
MOST_PRINTED = 1_000_000  # characters, after which the code is stopped
MOST_DRAWN = 2 * MOST_BYTES  # characters of pictures in base64, also more than can be kept
SHOWN = 20_000  # characters of them the model reads
ONLY_NAMED = "Files of the person are in the current folder, and only those that the code names in full and in quotes."

_COLOURS = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


async def offer(scope: ToolScope, session: AsyncSession) -> list[Tool]:
    if await missing(session, scope.me):
        return []
    reading = "off" if "read_file" in scope.off else scope.settings.tool_rules.get("read_file", "allow")
    return [ruled(scope, _runner(scope.me, scope.chat, reading))]


async def missing(session: AsyncSession, me: Identity) -> str | None:
    """What this person needs before Python can run."""
    if find_spec(PACKAGE) is None:
        return "Python runs at E2B, and the package for that is not installed. Install podium-chat[python] first."
    if "e2b" in await keys.available(session, me):
        return None
    return "Python runs at E2B, not on this computer. Add a key for E2B first. You get one at e2b.dev."


def _runner(me: Identity, chat: Conversation, reading: str) -> Tool:
    """`reading` is the rule for reading files. It counts for code as well, except for files of the chat itself."""
    places = "this chat" if reading == "off" else "this chat, of its project or of the person's library"
    return Tool(
        name="run_python",
        title="Running Python",
        description="Run Python code in a sandbox. Use it to calculate, to work with data, to draw charts and to make "
        "files. Returns what the code prints, the value of its last line, and errors. numpy, pandas, matplotlib and "
        f"scipy are there. There is no network. A file of {places} is in the current folder when the code names it in "
        "full and in quotes, for example open('sales.csv'). Charts shown with plt.show() and files that the code saves "
        "or changes in the current folder, not in folders inside it, are given to the person. Later calls can name "
        "them too, but do not know the variables of earlier ones.",
        schema={
            "type": "object",
            "properties": {"code": {"type": "string", "description": f"May take {SECONDS} seconds."}},
            "required": ["code"],
        },
        run=partial(_run, me, chat, reading),
    )


async def _run(me: Identity, chat: Conversation, reading: str, context: ToolContext, given: dict) -> ToolResult:
    text_of(given, "code")
    code = given["code"]
    async with context.runtime.db.read() as session:
        there = await files.in_reach(session, me.user_id, chat)
    if reading == "off":
        there = [file for file in there if file.conversation_id == chat.id]
    wanted = _named_in(code, there)
    if reading == "ask" and (outside := [file.name for file in wanted if file.conversation_id != chat.id]):
        await context.confirm(f"The code uses {', '.join(outside)}, and you want to be asked before files are read.")
    named = await _load(context, wanted)
    context.progress("Starting a sandbox")
    harvest = _Harvest()
    async with _sandbox(context.runtime, me) as sandbox:
        await _send(context, sandbox, named)
        before = {entry.path: entry.modified_time for entry in await sandbox.files.list(FOLDER)}
        context.progress("Running the code")
        ran = await _execute(sandbox, code)
        if ran.missed_a_file:
            ran.trouble += f"\n{ONLY_NAMED} {names_of(there)}"
        _take_charts(ran, harvest)
        images = [Image(data, _mime_of(name, data)) for name, data in harvest.made]
        await _take_files(sandbox, before, named, harvest)
    kept = await _keep(context, harvest)
    return ToolResult(
        _report(ran, kept, harvest.left_out),
        images=images,
        files=kept,
        data={"used": list(named)} if named else None,
        failed=bool(ran.trouble),
    )


# ---- files of the person ----


def _named_in(code: str, there: list[File]) -> list[File]:
    """Those whose whole names stand in the code as texts, or at the end of paths. Of those with the same name the
    first one, which is the closest to the chat."""
    found: dict[str, File] = {}
    for file in there:
        if file.name in code and re.search(rf"[\"'/]{re.escape(file.name)}[\"']", code):
            found.setdefault(file.name, file)
    return list(found.values())


async def _load(context: ToolContext, wanted: list[File]) -> dict[str, bytes]:
    """Their contents by name. Without one of them the code would fail, and with too much memory everything."""
    most = files.largest()
    if sum(file.size or 0 for file in wanted) > most:
        names = ", ".join(file.name for file in wanted)
        raise ToolFailed(f"{names}: too large for one run, which can use files of {most // 1_000_000} MB together.")
    contents = {}
    for file in wanted:
        try:
            contents[file.name] = await context.runtime.storage.get(file.storage_path)
        except FileNotFoundError as error:
            raise ToolFailed(f"{file.name}: {files.GONE}") from error
    return contents


async def _send(context: ToolContext, sandbox: Any, contents: dict[str, bytes]) -> None:
    """All of them within one limit, or the sandbox could reach its end before the code does."""
    try:
        async with asyncio.timeout(SENDING):
            for name, data in contents.items():
                context.progress(f"Copying {name}")
                await sandbox.files.write(f"{FOLDER}/{name}", data, request_timeout=0)  # that of E2B is one minute
    except TimeoutError as error:
        raise ToolFailed(
            f"{name} did not reach E2B within {SENDING // 60} minutes, so the code did not run. "
            "The connection is too slow for this much data."
        ) from error


# ---- what the model gets to know ----


def _report(ran: "_Ran", kept: list[File], left_out: list[str]) -> str:
    pieces = [
        _shortened("\n\n".join(filter(None, ["".join(ran.printed).rstrip(), *ran.values]))),
        _shortened(ran.trouble),
        f"Shown to the person and kept with this chat: {', '.join(file.name for file in kept)}" if kept else "",
        _shortened(f"Not kept, because they are empty, too large or too many: {', '.join(left_out)}")
        if left_out
        else "",
    ]
    text = _storable("\n\n".join(filter(None, pieces)))
    return text or "The code ran and printed nothing. Use print to see values."


def _shortened(text: str) -> str:
    """Without its middle when it is long: what went wrong stands at the end."""
    if len(text) <= SHOWN:
        return text
    half = SHOWN // 2
    return f"{text[:half]}\n[{len(text) - SHOWN} characters left out]\n{text[-half:]}"


def _storable(text: str) -> str:
    """Without colours, and without what no database keeps: zero bytes, and halves of characters."""
    return _COLOURS.sub("", text).replace("\0", "").encode(errors="replace").decode()


# ---- the sandbox ----


@asynccontextmanager
async def _sandbox(runtime: Runtime, me: Identity) -> AsyncIterator[Any]:
    """An AsyncSandbox that is removed afterwards. Whatever fails inside is told as a failure of E2B."""
    e2b = await asyncio.to_thread(importlib.import_module, PACKAGE)
    try:
        key = await keys.value_of(runtime, me, "e2b")
    except Problem as problem:
        raise ToolFailed(problem.message) from problem
    try:
        # Without a network, code that a web page talked the model into cannot send anything away.
        making = asyncio.create_task(
            e2b.AsyncSandbox.create(api_key=key, timeout=LIFETIME, allow_internet_access=False)
        )
        try:
            sandbox = await asyncio.shield(making)
        except asyncio.CancelledError:  # E2B makes it all the same, and nobody else would remove it
            runtime.jobs.soon(_remove(making))
            raise
        try:
            yield sandbox
        finally:
            runtime.jobs.soon(sandbox.kill())
    except ToolFailed:
        raise
    except e2b.AuthenticationException as error:
        raise ToolFailed("E2B did not accept the key. It has to be entered again in the settings.") from error
    except e2b.RateLimitException as error:
        raise ToolFailed("E2B gets too many requests at the moment. Try again in a minute.") from error
    except Exception as error:
        logger.warning("A sandbox at E2B failed", exc_info=error)
        raise ToolFailed(
            "E2B could not run the code to its end. It may be out of reach, or the code used too much memory."
        ) from error


async def _remove(making: asyncio.Task) -> None:
    await (await making).kill()


@dataclass(slots=True)
class _Ran:
    """What the code did, also when it had to be stopped."""

    printed: list[str] = field(default_factory=list)
    size: int = 0  # characters of it and of the values
    values: list[str] = field(default_factory=list)  # what it showed that is not a picture
    pictures: list[str] = field(default_factory=list)  # in base64
    drawn: int = 0  # characters of them
    trouble: str = ""
    missed_a_file: bool = False

    def on_print(self, message: Any) -> None:
        self.printed.append(message.line)
        self._count(printed=len(message.line))

    def on_result(self, result: Any) -> None:
        if picture := result.png or result.jpeg:
            self.pictures.append(picture)
            self._count(drawn=len(picture))
        elif result.text:
            self.values.append(f"Result: {result.text}")
            self._count(printed=len(result.text))

    def _count(self, printed: int = 0, drawn: int = 0) -> None:
        self.size += printed
        self.drawn += drawn
        if self.size > MOST_PRINTED or self.drawn > MOST_DRAWN:
            raise _ShowsTooMuch


class _ShowsTooMuch(Exception):
    pass


async def _execute(sandbox: Any, code: str) -> _Ran:
    ran = _Ran()
    watching = {"on_stdout": ran.on_print, "on_stderr": ran.on_print, "on_result": ran.on_result}
    try:
        async with asyncio.timeout(SECONDS):  # that of E2B only begins again with every line that is printed
            execution = await sandbox.run_code(code, timeout=0, **watching)
    except TimeoutError:
        ran.trouble = f"The code was stopped after {SECONDS} seconds."
    except _ShowsTooMuch:
        ran.trouble = "The code was stopped because it printed too much, or drew too many pictures."
    else:
        if error := execution.error:
            ran.trouble = error.traceback or f"{error.name}: {error.value}"
            ran.missed_a_file = error.name == "FileNotFoundError"
    return ran


# ---- what the code made ----


@dataclass(slots=True)
class _Harvest:
    made: list[tuple[str, bytes]] = field(default_factory=list)  # names and contents
    left_out: list[str] = field(default_factory=list)

    def room(self) -> int:
        """Bytes the next file may have."""
        return MOST_BYTES - sum(len(data) for _, data in self.made) if len(self.made) < MOST_FILES else 0

    def add(self, name: str, data: bytes) -> None:
        if 0 < len(data) <= self.room():
            self.made.append((name, data))
        else:
            self.left_out.append(name)


def _take_charts(ran: _Ran, harvest: _Harvest) -> None:
    number = 0
    for picture in ran.pictures:
        try:
            data = b64decode(picture)
        except ValueError:
            continue
        kind, mime = extract.recognise(data, "")
        if kind == "image":  # a provider refuses the whole chat when something else is sent as one
            number += 1
            harvest.add(f"chart-{number}.{mime.removeprefix('image/')}", data)


async def _take_files(sandbox: Any, before: dict[str, datetime], given: dict[str, bytes], harvest: _Harvest) -> None:
    """Those that are new or changed. `before` says when each one was changed last until the code ran, and `given`
    has the contents of those that the person already has."""
    for entry in sorted(await sandbox.files.list(FOLDER), key=lambda entry: entry.name):
        is_file = entry.type is not None and entry.type.value == "file"
        if is_file and before.get(entry.path) != entry.modified_time and not entry.name.startswith("."):
            data = await _download(sandbox, entry, harvest.room())
            if data != given.get(entry.name):
                harvest.add(entry.name, data)


async def _download(sandbox: Any, entry: Any, room: int) -> bytes:
    """The contents, or nothing when they are too large. A file can still grow after it was listed."""
    data = bytearray()
    if 0 < entry.size <= room:
        async with aclosing(await sandbox.files.read(entry.path, format="stream")) as pieces:
            async for piece in pieces:
                data += piece
                if len(data) > room:
                    return b""
    return bytes(data)


def _mime_of(name: str, data: bytes) -> str:
    return extract.recognise(data, name)[1]


async def _keep(context: ToolContext, harvest: _Harvest) -> list[File]:
    kept, place = [], (context.runtime, context.user_id, context.chat_id)
    for name, data in harvest.made:
        name = files.tidy_name(name) or "file"
        try:
            kept.append(await files.keep(*place, name, _mime_of(name, data), data))
        except Problem:  # a guest has no room left
            harvest.left_out.append(name)
    return kept
