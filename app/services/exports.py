"""Taking data out: one chat as Markdown or JSON, or everything as a zip.

The records here are Podium's own format. An import reads them back, and the readers for the files of
other apps turn what they find into the same records, so there is one way into the database.
"""

import asyncio
import json
import math
import re
import unicodedata
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    TypeAdapter,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    model_validator,
)
from sqlalchemy import ColumnElement, Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.auth import Identity
from app.db import now
from app.models import Conversation, File, Message, Project, Prompt, Skill
from app.runs.manager import RunOptions
from app.runs.parts import (
    ErrorOut,
    Link,
    MessageStatus,
    ModelUsed,
    Part,
    ReasoningPart,
    TextPart,
    ToolPart,
    UsageOut,
)
from app.runtime import Runtime
from app.services import chats, memories, user_settings
from app.services.user_settings import ModelRef

FORMAT, VERSION = "podium", 1  # a newer version is one that an older Podium would read wrongly
UNFINISHED = ("pending", "approval", "running")
FIRST_YEAR = 1971
PACKED_ALREADY = ("image", "pdf", "audio")  # packing them again costs time and saves nothing


# ---- the format ----


def clean(value: Any) -> Any:
    """Without what no database takes: zero characters, halves of a character, numbers that are none."""
    match value:
        case str():
            return value.replace("\x00", "").encode("utf-8", "replace").decode()
        case float() if not math.isfinite(value):
            return None
        case list():
            return [clean(item) for item in value]
        case dict():
            return {clean(key): clean(item) for key, item in value.items()}
    return value


_DATE = TypeAdapter(datetime)


def as_moment(value: Any) -> datetime | None:
    """Exports write a date as seconds, as text or not at all. One nobody can read must not lose a chat."""
    if not value:
        return None
    try:
        moment = _DATE.validate_python(value)
        moment = moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)
    except (ValueError, OverflowError):
        return None
    if moment.year < FIRST_YEAR:  # how some apps write "no date". Not every system can show one that old
        return None
    return min(moment, now())


def _each(kind: Any) -> BeforeValidator:
    """One entry that cannot be read is left out, and the others stay."""
    adapter = TypeAdapter(kind)

    def readable(values: Any) -> list:
        found = []
        for value in values if isinstance(values, list) else []:
            try:
                found.append(adapter.validate_python(value))
            except ValidationError:
                continue
        return found

    return BeforeValidator(readable)


Moment = Annotated[datetime | None, BeforeValidator(as_moment)]


class _Record(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    @model_validator(mode="before")
    @classmethod
    def _null_means_left_out(cls, data: Any) -> Any:
        return {name: value for name, value in data.items() if value is not None} if isinstance(data, dict) else data


class FileRecord(_Record):
    id: str
    name: str = "File"
    mime: str = ""
    path: str | None = None  # of its contents in the zip
    text: str | None = None  # the contents, where an app hands out only the words of a file
    created_at: Moment = None


class MessageRecord(_Record):
    id: str
    parent: str | None = None
    role: Literal["user", "assistant"]
    status: MessageStatus = "complete"
    parts: Annotated[list[Part], _each(Part)] = []
    model: ModelUsed | None = None
    usage: UsageOut | None = None
    error: ErrorOut | None = None
    created_at: Moment = None
    finished_at: Moment = None

    @model_validator(mode="after")
    def _is_settled(self) -> "MessageRecord":
        """Outside of Podium nothing goes on, and a source is a page on the web and nothing else."""
        if self.status == "running":
            self.status = "interrupted"
        for part in self.parts:
            if part.type == "tool":
                part.status = "stopped" if part.status in UNFINISHED else part.status
                part.sources = _pages(part.sources)
            elif part.type == "sources":
                part.items = _pages(part.items)
        return self


def _pages(links: list[Link]) -> list[Link]:
    return [link for link in links if link.url.startswith(("https://", "http://"))]


def _if_readable(value: Any, read: ValidatorFunctionWrapHandler) -> Any:
    try:
        return read(value)
    except ValidationError:
        return None


class ChatSettings(_Record):
    """How the composer was set. Which tools a chat may use without asking stays where the person said so."""

    model: Annotated[ModelRef | None, WrapValidator(_if_readable)] = None
    effort: Annotated[str | None, WrapValidator(_if_readable)] = None
    options: Annotated[RunOptions | None, WrapValidator(_if_readable)] = None


class ChatRecord(_Record):
    """The whole tree of a chat, or one branch of it."""

    format: Literal["podium"] = FORMAT
    version: int = VERSION
    id: str
    origin: str | None = None  # the app it was written in, and its id there
    title: str | None = None
    named_by_user: bool = False
    project: str | None = None
    settings: ChatSettings = ChatSettings()
    leaf: str | None = None  # the last message of the branch being shown
    pinned_at: Moment = None
    archived_at: Moment = None
    created_at: Moment = None
    updated_at: Moment = None
    messages: Annotated[list[MessageRecord], _each(MessageRecord)] = []
    files: Annotated[list[FileRecord], _each(FileRecord)] = []


class ProjectRecord(_Record):
    id: str
    name: str
    instructions: str = ""
    settings: dict = {}
    pinned_at: Moment = None
    created_at: Moment = None
    updated_at: Moment = None
    files: Annotated[list[FileRecord], _each(FileRecord)] = []


class PromptRecord(_Record):
    name: str
    content: str
    created_at: Moment = None
    updated_at: Moment = None


class SkillRecord(_Record):
    name: str
    description: str = ""
    body: str
    files: dict[str, str] = {}
    enabled: bool = True
    created_at: Moment = None
    updated_at: Moment = None


class MemoryRecord(_Record):
    category: str = "fact"
    content: str
    created_at: Moment = None
    updated_at: Moment = None


class LibraryRecord(_Record):
    """What belongs to a person and not to one chat."""

    format: Literal["podium"] = FORMAT
    version: int = VERSION
    made_at: Moment = None
    settings: dict = {}
    projects: Annotated[list[ProjectRecord], _each(ProjectRecord)] = []
    prompts: Annotated[list[PromptRecord], _each(PromptRecord)] = []
    skills: Annotated[list[SkillRecord], _each(SkillRecord)] = []
    memories: Annotated[list[MemoryRecord], _each(MemoryRecord)] = []
    files: Annotated[list[FileRecord], _each(FileRecord)] = []


# ---- for the readers of other apps' files ----


def as_dict(value: Any) -> dict:
    """Any field of a foreign file can be missing, null or something new. Then it counts as empty."""
    return value if isinstance(value, dict) else {}


def as_dicts(value: Any) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def as_text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def made_up_id(raw: dict) -> str:
    """For a chat without an id: the same one for the same chat, so that importing it again adds nothing."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(raw)))


def pages_in(value: Any) -> dict[str, Link]:
    """Every page that is named somewhere inside, by address. Where exactly has changed too often to rely on."""
    pages: dict[str, Link] = {}
    if isinstance(value, dict):
        if url := as_text(value.get("url")):
            pages[url] = Link(url=url, title=as_text(value.get("title")))
        value = list(value.values())
    for item in value if isinstance(value, list) else []:
        for url, link in pages_in(item).items():
            pages.setdefault(url, link)
    return pages


class ReplyParts:
    """Puts a reply together from what another app wrote down, in the steps Podium itself would have made.

    A step is one answer of the model: thoughts, text and tool calls. What follows a result is the next.
    """

    def __init__(self) -> None:
        self.parts: list = []
        self._step = 0
        self._answered = False
        self._waiting: list[ToolPart] = []

    def say(self, text: str, goes_on: bool = False) -> None:
        """`goes_on`: the text before it was cut off, and this is the rest."""
        if goes_on and self.parts and self.parts[-1].type == "text":
            self.parts[-1].text += text
        elif text.strip():
            self._add(TextPart(text=text))

    def think(self, text: str, ms: int | None = None) -> None:
        if text.strip():
            self._add(ReasoningPart(text=text, ms=ms))

    def document(self, text: str, language: str) -> None:
        """Something the app showed beside the chat. Prose has no language."""
        if not language or not text.strip():
            return self.say(text)
        text = text.strip("\n")
        longest = max(map(len, re.findall("`{3,}", text)), default=2)
        fence = "`" * (longest + 1)
        self.say(f"{fence}{language}\n{text}\n{fence}")

    def call(self, name: str, input: dict, id: str = "") -> ToolPart:
        # Providers take only these characters in the name of a tool, also in one from long ago.
        plain = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")[:64] or "tool"
        number = sum(part.type == "tool" for part in self.parts) + 1
        part = ToolPart(id=id or f"call_{number}", name=plain, title=name, input=input, status="done")
        self._add(part)
        self._waiting.append(part)
        return part

    def result(
        self, name: str, output: str, id: str = "", *, failed: bool = False, sources: Iterable[Link] = ()
    ) -> None:
        part = self._call_for(name, id) or self.call(name, {}, id)
        if part in self._waiting:
            self._waiting.remove(part)
        part.output = "\n\n".join(filter(None, [part.output, output]))
        part.status = "error" if failed else part.status
        part.sources = [*part.sources, *sources]
        self._answered = True

    def show(self, part: Any) -> None:
        """A picture, or anything else that is no answer of the model."""
        self.parts.append(part)

    def _add(self, part: Any) -> None:
        if self._answered:
            self._step += 1
            self._answered = False
        part.step = self._step
        self.parts.append(part)

    def _call_for(self, name: str, id: str) -> ToolPart | None:
        """By its id where there is one. Else the first of that name without a result, or more for the last one."""
        calls = [part for part in self.parts if part.type == "tool"]
        if id:
            return next((part for part in calls if part.id == id), None)
        waiting = [part for part in self._waiting if part.title == name] or self._waiting
        answered = [part for part in reversed(calls) if part.title == name]
        return next(iter([*waiting, *answered]), None)


# ---- names of files ----

_UNSAFE = set('<>:"/\\|?*')
NAME_BYTES = 120  # systems allow 255, and an unpacked folder adds its own path
LONGEST_ENDING = 20
_WINDOWS_OWN = re.compile(r"(con|prn|aux|nul|(com|lpt)[0-9\u00b9\u00b2\u00b3]) *(\..*)?", re.IGNORECASE)


def _safe(name: str) -> str:
    """Only what every system takes in a name. No marks that turn the direction of the text either."""
    plain = unicodedata.normalize("NFC", name)
    plain = "".join(" " if char in _UNSAFE or unicodedata.category(char)[0] in "CZ" else char for char in plain)
    return " ".join(plain.split()).encode()[:NAME_BYTES].decode(errors="ignore").strip(" .")


def _stem_and_ending(name: str) -> tuple[str, str]:
    """The two halves of the name a stored file gets, as every system takes them."""
    stem, _, ending = name.rpartition(".")
    ending = _safe(ending)
    if not stem or not ending or len(ending) > LONGEST_ENDING:
        stem, ending = name, ""
    stem = _safe(stem) or "File"
    if _WINDOWS_OWN.fullmatch(stem):  # there these are devices, whatever the ending
        stem = f"_{stem}"
    return stem, ending and f".{ending}"


def file_name(title: str | None, moment: datetime, ending: str = "") -> str:
    """For example "2025-10-20 Sourdough starter.md"."""
    return f"{moment.astimezone():%Y-%m-%d} {_safe(title or '') or 'Untitled'}{ending}"


# ---- Markdown ----


def markdown(chat: ChatRecord, thinking: bool = False) -> str:
    """The branch being shown, for people to read: who said what, and which pages a reply used."""
    paths = {file.id: file.path for file in chat.files}
    sections = [f"# {_plain(chat.title or 'Untitled')}", _dates(chat)]
    sections += [_section(message, paths, thinking) for message in _shown(chat)]
    return "\n\n".join(filter(None, sections)) + "\n"


def _shown(chat: ChatRecord) -> list[MessageRecord]:
    by_id = {message.id: message for message in chat.messages}
    path = []
    next_id = chat.leaf
    while message := by_id.pop(next_id, None):
        path.append(message)
        next_id = message.parent
    return path[::-1]


def _dates(chat: ChatRecord) -> str:
    days = [
        f"{day.day} {day:%B %Y}" for day in map(datetime.astimezone, filter(None, [chat.created_at, chat.updated_at]))
    ]
    return " to ".join(dict.fromkeys(days))


def _section(message: MessageRecord, paths: dict[str, str | None], thinking: bool) -> str:
    blocks = [f"## {_speaker(message)}"]
    typed = message.role == "user"
    blocks += [_block(part, paths, thinking, typed) for part in message.parts]
    return "\n\n".join(filter(None, [*blocks, _ending(message), _sources(message)]))


def _speaker(message: MessageRecord) -> str:
    if message.role == "user":
        return "You"
    if message.model is None:
        return "Assistant"
    name = message.model.name or message.model.id
    return _line(f"{name} ({message.model.connection})" if message.model.connection else name)


def _block(part: Any, paths: dict[str, str | None], thinking: bool, typed: bool) -> str:
    match part.type:
        case "text":
            return _nested(part.text, typed)
        case "reasoning":
            return _quoted(f"*Thinking*\n\n{_nested(part.text, typed)}") if thinking else ""
        case "quote":
            return _quoted(_nested(part.text, typed))
        case "file":
            path = paths.get(str(part.file_id))
            link = f"[{_plain(part.name)}](<../{path}>)"
            return f"{'!' if part.kind == 'image' else ''}{link}" if path else _quiet(f"File: {part.name}")
        case "tool":
            return _quiet(part.title or part.name)
        case "skill":
            return _quiet(f"With the skill {part.name}")
        case "search":
            return _quiet(f"Searched the web: {part.query}")
        case "notice":
            return _quiet(part.text)
    return ""


# What stays: escaped signs, code, addresses in <> and <br>, which is a new line in the chat, too. Then the start of any
# other HTML tag. The length is a limit for the time that very odd lines take.
_CODE = r"(?<!`)(`+)(?!`).{1,2000}?(?<!`)\1(?!`)"
_TAG = re.compile(rf"\\.|{_CODE}|<(?!br\b|[\w+.-]+:|[^\s<>]+@)(?=[A-Za-z/!?][^<>]*>)", re.IGNORECASE)


def _nested(text: str, typed: bool) -> str:
    """As the chat shows it: headings go below the one that names the speaker, HTML is text, and what a person
    `typed` keeps its lines. A code block that was cut off ends here."""
    lines, fence = [], ""
    written = text.split("\n")
    for line, following in zip(written, [*written[1:], ""], strict=True):
        mark = re.match(r"\s*(`{3,}(?=[^`]*$)|~{3,})", line)
        if not fence and mark:
            fence = mark[1]
        elif not fence:
            line = re.sub(r"^ {0,3}(#{1,6})(?=\s)", lambda found: "#" * min(len(found[1]) + 2, 6), line)
            line = _TAG.sub(lambda found: "\\<" if found[0] == "<" else found[0], line)
            if typed and line.strip() and following.strip():
                line = f"{line.rstrip()}  "
        elif mark and mark[1].startswith(fence) and not line.strip().strip(fence[0]):
            fence = ""
        lines.append(line)
    return "\n".join([*lines, fence] if fence else lines)


def _ending(message: MessageRecord) -> str:
    match message.status:
        case "stopped":
            return "*This reply was stopped.*"
        case "interrupted":
            return "*This reply was cut off.*"
        case "error":
            return _quiet(f"This reply failed: {message.error.message}" if message.error else "This reply failed.")
    return ""


def _sources(message: MessageRecord) -> str:
    """The pages a reply names. Where it names none, those its tools found."""
    named = [link for part in message.parts if part.type == "sources" for link in part.items]
    found = named or [link for part in message.parts if part.type == "tool" for link in part.sources]
    titles: dict[str, str] = {}
    for link in found:
        titles[link.url] = titles.get(link.url) or link.title
    lines = [
        f"{number}. [{_plain(title or url)}](<{_address(url)}>)"
        for number, (url, title) in enumerate(titles.items(), 1)
    ]
    return "\n".join(["**Sources**", "", *lines]) if lines else ""


def _address(url: str) -> str:
    """Without the few characters that would end a link before its time."""
    return re.sub(r"[\s<>\\]", lambda found: quote(found[0]), url)


def _line(text: str) -> str:
    return " ".join(text.split())


def _plain(text: str) -> str:
    """One line in which no character means anything to Markdown."""
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", _line(text))


def _quiet(text: str) -> str:
    return f"*{_plain(text)}*"


def _quoted(text: str) -> str:
    return "\n".join(f"> {line}".rstrip() for line in text.split("\n"))


# ---- from the database ----


async def one_chat(runtime: Runtime, me: Identity, chat_id: uuid.UUID) -> ChatRecord:
    """The branch being shown, without the contents of files."""
    async with runtime.db.read() as session:
        chat = await chats.get_chat(session, me.user_id, chat_id)
        return _chat_record(chat, await chats.branch(session, chat.id, chat.leaf_id), [])


def _chat_record(chat: Conversation, messages: list[Message], files: list[FileRecord]) -> ChatRecord:
    return ChatRecord(
        id=str(chat.id),
        origin=chat.origin or f"{FORMAT}:{chat.id}",
        title=chat.title,
        named_by_user=chat.named_by_user,
        project=str(chat.project_id) if chat.project_id else None,
        settings=chat.settings,
        leaf=str(chat.leaf_id) if chat.leaf_id else None,
        pinned_at=chat.pinned_at,
        archived_at=chat.archived_at,
        created_at=chat.created_at,
        updated_at=chat.updated_at,
        messages=[_message_record(message) for message in messages],
        files=files,
    )


def _message_record(message: Message) -> MessageRecord:
    return MessageRecord(
        id=str(message.id),
        parent=str(message.parent_id) if message.parent_id else None,
        role=message.role,
        status=message.status,
        parts=message.parts,
        model=message.model,
        usage=message.usage,
        error=message.error,
        created_at=message.created_at,
        finished_at=message.finished_at,
    )


async def everything(runtime: Runtime, me: Identity) -> AsyncIterator[bytes]:
    """A zip with all of a person's data, made while it is sent, so its size does not matter."""
    package = _Package(runtime)
    async with runtime.db.read() as session:
        library = await _library(session, me.user_id, package)
        chat_ids = await _chat_ids(session, me.user_id)
    yield await package.add("podium.json", library.model_dump_json(indent=2))
    async for piece in package.contents():
        yield piece
    for chat_id in chat_ids:
        async with runtime.db.read() as session:
            chat = await session.get(Conversation, chat_id)
            if chat is None:  # deleted while the export was on its way
                continue
            messages = await chats.messages_of(session, chat_id)
            files = await session.scalars(_files(File.conversation_id == chat_id))
            record = _chat_record(chat, messages, [package.file_record(file) for file in files])
        yield await package.add_chat(record)
        async for piece in package.contents():
            yield piece
    yield await package.end()


async def _chat_ids(session: AsyncSession, user_id: str) -> list[uuid.UUID]:
    seen = (Conversation.user_id == user_id, Conversation.leaf_id.is_not(None), ~Conversation.temporary)
    return list(await session.scalars(select(Conversation.id).where(*seen).order_by(Conversation.created_at)))


def _files(*which: ColumnElement[bool]) -> Select:
    """Without the text that was read from them, which can be long and is not exported."""
    return select(File).where(*which).order_by(File.created_at).options(defer(File.text))


async def _library(session: AsyncSession, user_id: str, package: "_Package") -> LibraryRecord:
    async def mine(table) -> list:
        return list(await session.scalars(select(table).where(table.user_id == user_id).order_by(table.created_at)))

    in_project: dict[uuid.UUID | None, list[FileRecord]] = {}
    for file in await session.scalars(_files(File.user_id == user_id, File.conversation_id.is_(None))):
        in_project.setdefault(file.project_id, []).append(package.file_record(file))
    return LibraryRecord(
        made_at=now(),
        settings=(await user_settings.load(session, user_id)).model_dump(mode="json"),
        projects=[
            ProjectRecord(**_columns(project, ProjectRecord), files=in_project.get(project.id, []))
            for project in await mine(Project)
        ],
        prompts=[PromptRecord(**_columns(prompt, PromptRecord)) for prompt in await mine(Prompt)],
        skills=[SkillRecord(**_columns(skill, SkillRecord)) for skill in await mine(Skill)],
        memories=[MemoryRecord(**_columns(memory, MemoryRecord)) for memory in await memories.listed(session, user_id)],
        files=in_project.get(None, []),
    )


def _columns(row: Any, record: type[_Record]) -> dict:
    """The columns of a row that the record has as well."""
    values = {name: getattr(row, name) for name in record.model_fields if hasattr(row, name)}
    return values | ({"id": str(row.id)} if "id" in values else {})


class _Package:
    """A zip that is handed on piece by piece while it is written."""

    def __init__(self, runtime: Runtime) -> None:
        self._runtime = runtime
        self._pipe = _Pipe()
        self._zip = zipfile.ZipFile(self._pipe, "w", zipfile.ZIP_DEFLATED)
        self._taken: dict[str, int] = {}
        self._paths: dict[str, str] = {}  # where each stored content is in the zip
        self._to_add: list[File] = []

    def file_record(self, file: File) -> FileRecord:
        """Contents that several files share are in the zip once."""
        if file.storage_path not in self._paths:
            stem, ending = _stem_and_ending(file.name)
            self._paths[file.storage_path] = self._free_path(f"files/{stem}", ending)
            self._to_add.append(file)
        path = self._paths[file.storage_path]
        return FileRecord(id=str(file.id), name=file.name, mime=file.mime, path=path, created_at=file.created_at)

    async def add(self, path: str, data: str | bytes, packing: int = zipfile.ZIP_DEFLATED) -> bytes:
        await asyncio.to_thread(self._zip.writestr, path, data, packing)
        return self._pipe.take()

    async def add_chat(self, chat: ChatRecord) -> bytes:
        name = file_name(chat.title, chat.created_at or now())
        path = self._free_path(f"chats/{name}", ".json").removesuffix(".json")
        await asyncio.to_thread(self._write_chat, chat, path)
        return self._pipe.take()

    def _write_chat(self, chat: ChatRecord, path: str) -> None:
        self._zip.writestr(f"{path}.json", chat.model_dump_json(indent=2))
        self._zip.writestr(f"{path}.md", markdown(chat))

    async def contents(self) -> AsyncIterator[bytes]:
        """Of every file that was mentioned since the last time."""
        files, self._to_add = self._to_add, []
        for file in files:
            try:
                data = await self._runtime.storage.get(file.storage_path)
            except Exception as error:
                if _is_gone(error):
                    continue
                raise
            packing = zipfile.ZIP_STORED if file.kind in PACKED_ALREADY else zipfile.ZIP_DEFLATED
            yield await self.add(self._paths[file.storage_path], data, packing)

    async def end(self) -> bytes:
        await asyncio.to_thread(self._zip.close)
        return self._pipe.take()

    def _free_path(self, stem: str, ending: str) -> str:
        """A name that is not in the zip yet, also not for a system that ignores capital letters."""
        key = (stem + ending).casefold()
        while True:
            self._taken[key] = number = self._taken.get(key, 0) + 1
            path = f"{stem} ({number}){ending}" if number > 1 else stem + ending
            if number == 1 or path.casefold() not in self._taken:
                self._taken.setdefault(path.casefold(), 1)
                return path


def _is_gone(error: Exception) -> bool:
    """The contents are not there, which is not the same as a storage that does not answer. S3 has a code for it."""
    code = getattr(error, "response", {}).get("Error", {}).get("Code")
    return isinstance(error, FileNotFoundError) or code == "NoSuchKey"


class _Pipe:
    """What the zip is written into. It cannot be wound back, so nothing has to be kept."""

    def __init__(self) -> None:
        self._pieces: list[bytes] = []

    def write(self, data: bytes) -> int:
        self._pieces.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        """Nothing waits here."""

    def take(self) -> bytes:
        pieces, self._pieces = self._pieces, []
        return b"".join(pieces)
