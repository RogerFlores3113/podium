"""Taking data in: the file that ChatGPT, Claude or another Podium gives out.

An import is one job in the background. A thread reads the file chat by chat, and they are written in small
batches, so its size does not matter and everything else goes on in between. Importing a file again adds
only what is new. That is also how an import goes on that was cut off.

Nothing in a file reaches a model before the person agrees: memories wait, and instructions, skills and
settings are offered in the answer.
"""

import asyncio
import codecs
import errno
import json
import logging
import lzma
import re
import textwrap
import uuid
import zipfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from itertools import batched
from typing import Any, BinaryIO, Literal, get_args
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.config import settings
from app.db import new_id, now
from app.errors import Problem, invalid, not_found
from app.models import Conversation, File, Import, Message, Project, Prompt, Skill
from app.runs.parts import plain_text
from app.runtime import Runtime
from app.services import chats, extract, files, import_chatgpt, import_claude, memories, user_settings
from app.services.exports import (
    FORMAT,
    VERSION,
    ChatRecord,
    FileRecord,
    LibraryRecord,
    MemoryRecord,
    MessageRecord,
    ProjectRecord,
    PromptRecord,
    SkillRecord,
    clean,
)
from app.services.user_settings import UserSettings

logger = logging.getLogger(__name__)

APPS = {"chatgpt": import_chatgpt.APP, "claude": import_claude.APP, FORMAT: "Podium"}

PIECE = 1024 * 1024  # bytes read at once
LONGEST_CHAT = 100_000_000  # characters
LARGEST_FILE = 512 * 1024 * 1024  # bytes
MOST_UNPACKED = 20 * 1024**3  # bytes
MOST_HOSTED = 2 * 1024**3  # bytes: the disk of the server is shared by everyone
BATCH = 150_000  # characters: about a tenth of a second in which nothing else can be written
CHATS_REMOVED_AT_ONCE = 20
IDS_AT_ONCE = 5_000

UNKNOWN = "This is not an export Podium knows. Choose the zip or the JSON file you got from ChatGPT, Claude or Podium."
INCOMPLETE = "This file is damaged or not complete. Download it again, then import it again."
LOCKED = "This file is protected with a password. Unpack it, then import the file conversations.json from it."
PACKED_STRANGELY = "Podium cannot unpack this file. Unpack it, then import the file conversations.json from it."
TOO_LARGE = (
    "This file is larger than Podium can import. "
    "If it is a zip, unpack it, then import the file conversations.json from it."
)
TOO_NEW = "This export was made by a newer Podium. Update Podium, then import it again."
CLOSED = "Podium was closed before this import was done. Import the same file again. Nothing will be there twice."
CRASHED = (
    "This import stopped because something went wrong inside Podium. The log has the details. "
    "Import the same file again to go on. Nothing will be there twice."
)
FULL = "The disk is full. Make room, then import the same file again. Nothing will be there twice."
BUSY = "Another import is still running. Wait until it is done, then import this file."
NO_GUESTS = "Guests cannot import chats. Sign in with an account first."

# Models and search engines belong to connections, which no export has. Rules that let tools run without
# asking are never taken from a file.
OFFERED_SETTINGS = ("about", "instructions", "name_chats", "memory", "memory_from_chats", "past_chats", "ui")


class Counts(BaseModel):
    state: Literal["working", "done", "failed"] = "working"
    chats: int = 0  # new ones, and ones that got new messages
    messages: int = 0
    files: int = 0
    skipped: int = 0  # chats that had nothing new, nothing in them, or could not be read
    unreadable: int = 0  # how many of those could not be read
    projects: int = 0
    prompts: int = 0
    skills: int = 0
    memories: int = 0  # that wait for the person
    error: str | None = None


class Offer(BaseModel):
    """Something in the file that would change what models are told. It is the person who applies it."""

    kind: Literal["settings", "project", "skill"]
    id: uuid.UUID | None = None  # of the project or the skill
    name: str  # of the setting, the project or the skill
    change: dict  # what to send to PATCH /settings, /projects/{id} or /skills/{id}


class Damaged(Exception):
    """The file cannot be read, or not further. The message is a sentence for the person."""


# ---- reading the file ----

_GAP = re.compile(r"[\s,]*")
_LIST = re.compile(r"conversations(-\d+)?\.json")
_NAME = re.compile(r"[\w-]{1,64}")


def items(file: BinaryIO) -> Iterator[Any]:
    """The entries of a JSON list one by one, or the only thing in the file. Raises Damaged where it breaks.

    Just the entry being read is in memory, so the list can be of any length.
    """
    decode = codecs.getincrementaldecoder("utf-8-sig")("replace").decode
    scan = json.JSONDecoder(strict=False).raw_decode
    text, at, in_list, ended = "", 0, False, False
    while True:
        at = _GAP.match(text, at).end()
        if not in_list and text[at : at + 1] == "[":
            in_list, at = True, at + 1
            continue
        if in_list and text[at : at + 1] == "]":
            return
        try:
            item, end = scan(text, at)
        except json.JSONDecodeError as error:
            end, broken = None, not _goes_on(error, text)
        except (ValueError, RecursionError):  # a number or a nesting beyond all measure
            end, broken = None, True
        if end is not None and (end < len(text) or ended):
            yield item
            at = end
            if not in_list:
                return
            continue
        if end is None and (ended or broken) or len(text) - at > LONGEST_CHAT:
            raise Damaged(INCOMPLETE)
        data = file.read(max(PIECE, len(text) - at))
        ended = not data
        text, at = text[at:] + decode(data, final=ended), 0


def _goes_on(error: json.JSONDecodeError, text: str) -> bool:
    """The rest is only not read yet. Anything else than an open string fails right at the end then."""
    return error.msg.startswith("Unterminated string") or error.pos > len(text) - 20


class ExportFile:
    """The file somebody chose, opened: which app it is from, and everything in it."""

    def __init__(self, file: BinaryIO):
        """Raises Damaged when it is no export."""
        self._file = file
        with _in_words():
            self._zip = _as_zip(file)
            self._names = _names_in(self._zip) if self._zip else {}
            self._lists = sorted(filter(_LIST.fullmatch, self._names))
            self.source = self._recognise()

    def records(self) -> Iterator[ChatRecord | LibraryRecord | None]:
        """Chats, and what belongs to none of them. None stands for one nobody can read."""
        documents = self._lists if self._zip else [""]
        if self.source == "chatgpt":
            reader = import_chatgpt.Reader(self._names)
            yield from self._converted(documents, reader.chat)
            yield reader.library()  # it learns about the person from the chats
        elif self.source == "claude":
            projects, told = (list(self._items(name)) for name in ("projects.json", "memories.json"))
            yield import_claude.library(projects, told)  # first, because chats name their project
            yield from self._converted(documents, import_claude.chat)
        else:
            chats_in_zip = [name for name in self._names if name.startswith("chats/") and name.endswith(".json")]
            yield from self._converted(["podium.json", *chats_in_zip] if self._zip else [""], _podium_record)

    def contents(self, path: str | None) -> bytes | None:
        """None when the file is not in the zip, or cannot be used."""
        info = self._names.get(path or "")
        if info is None or info.file_size > LARGEST_FILE:
            return None
        try:
            with _in_words():
                return self._zip.read(info)
        except Damaged:
            return None

    def close(self) -> None:
        if self._zip:
            self._zip.close()
        self._file.close()

    def _recognise(self) -> str:
        first = self._first_of(["podium.json", *self._lists] if self._zip else [""])
        if first.get("format") == FORMAT:
            version = first.get("version")
            if isinstance(version, int) and version > VERSION:
                raise Damaged(TOO_NEW)
            return FORMAT
        if "mapping" in first:
            return "chatgpt"
        if "chat_messages" in first:
            return "claude"
        if not first and self._lists:  # an account without chats
            if self._names.keys() & {"projects.json", "memories.json", "users.json"}:
                return "claude"
            if self._names.keys() & {"chat.html", "message_feedback.json", "user.json"}:
                return "chatgpt"
        raise Damaged(UNKNOWN)

    def _first_of(self, names: list[str]) -> dict:
        return next((item for name in names for item in self._items(name) if isinstance(item, dict)), {})

    def _items(self, name: str) -> Iterator[Any]:
        """Of one JSON file in the zip, or of the file itself. One that is not there has none."""
        if self._zip and name not in self._names:
            return
        with _in_words():
            self._file.seek(0)
            yield from items(self._zip.open(self._names[name]) if self._zip else self._file)

    def _converted(self, names: list[str], convert: Callable[[dict], Any]) -> Iterator[Any]:
        for name in names:
            for item in self._items(name):
                yield _tried(convert, item)


def _tried(convert: Callable[[dict], Any], item: Any) -> Any:
    """One chat in a shape nobody has seen must not cost the others, also not later when it is written."""
    try:
        record = convert(item)
        record.model_dump(mode="json")  # refuses what is nested too deeply
        return record
    except Exception as error:
        logger.warning("A chat in an import could not be read: %s", type(error).__name__)
        return None


def _podium_record(raw: dict) -> ChatRecord | LibraryRecord:
    return (ChatRecord if "messages" in raw else LibraryRecord).model_validate(raw)


@contextmanager
def _in_words() -> Iterator[None]:
    """A person hears what to do about a file that cannot be unpacked."""
    try:
        yield
    except NotImplementedError:
        raise Damaged(PACKED_STRANGELY) from None
    except RuntimeError:  # how Python says that a password is needed
        raise Damaged(LOCKED) from None
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, ValueError, OSError):
        raise Damaged(INCOMPLETE) from None


def _as_zip(file: BinaryIO) -> zipfile.ZipFile | None:
    file.seek(0)
    start = file.read(1000).lstrip(b"\xef\xbb\xbf \t\r\n")
    if start.startswith((b"{", b"[")):
        return None
    if start.startswith(b"PK\x03\x04") or zipfile.is_zipfile(file):
        return zipfile.ZipFile(file)
    raise Damaged(UNKNOWN)


def _names_in(package: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """The files by their place next to the main one: a Mac puts a zip it made again into a folder."""
    infos = [info for info in package.infolist() if not info.is_dir() and not info.filename.startswith("__MACOSX/")]
    if sum(info.file_size for info in infos) > largest():
        raise Damaged(TOO_LARGE)
    names = [info.filename for info in infos]
    main = [name for name in names if name.endswith("podium.json") or _LIST.fullmatch(name.rpartition("/")[2])]
    folder = "".join(min(main, key=lambda name: name.count("/"), default="").rpartition("/")[:2])
    return {info.filename.removeprefix(folder): info for info in infos if info.filename.startswith(folder)}


def _batches(records: Iterator[ChatRecord | LibraryRecord | None]) -> Iterator[LibraryRecord | list[ChatRecord | None]]:
    """As many chats as one short write takes. What belongs to no chat comes alone."""
    batch: list[ChatRecord | None] = []
    weight, origins, damage = 0, set(), None
    try:
        for record in records:
            alone = isinstance(record, LibraryRecord)
            repeated = isinstance(record, ChatRecord) and record.origin in origins
            if batch and (alone or repeated or weight > BATCH):
                yield batch
                batch, weight, origins = [], 0, set()
            if alone:
                yield record
                continue
            batch.append(record)
            if record:
                weight += _weight(record)
                origins.add(record.origin)
    except Damaged as error:
        damage = error
    if batch:
        yield batch
    if damage:
        raise damage


def _weight(chat: ChatRecord) -> int:
    """How long it takes to write, more or less: the text goes into an index, and every row takes a moment."""
    parts = (part for message in chat.messages for part in message.parts)
    texts = (getattr(part, "text", None) or getattr(part, "output", None) or "" for part in parts)
    return sum(map(len, texts)) + 500 * len(chat.messages)


# ---- the job ----


@dataclass
class _Work:
    import_id: uuid.UUID = field(default_factory=new_id)
    stopped: bool = False
    ended: asyncio.Event = field(default_factory=asyncio.Event)


_at_work: WeakKeyDictionary[Runtime, dict[str, _Work]] = WeakKeyDictionary()  # one per person


def largest() -> int:
    """Bytes an export may have, also when it is unpacked."""
    return MOST_HOSTED if settings.hosted else MOST_UNPACKED


def is_full_disk(error: Exception) -> bool:
    cause = getattr(error, "orig", None)  # what the database said
    return getattr(error, "errno", None) in (errno.ENOSPC, errno.EDQUOT) or "disk is full" in str(cause)


def check_may_begin(runtime: Runtime, me: Identity) -> None:
    if me.guest:
        raise Problem(403, "guest", NO_GUESTS)
    if _at_work_for(runtime, me):
        raise Problem(409, "busy", BUSY)


async def begin(runtime: Runtime, me: Identity, file: BinaryIO, name: str) -> Import:
    """Look at the file and read it in the background. It is closed when that is over."""
    try:
        check_may_begin(runtime, me)
    except Problem:
        file.close()
        raise
    at_work = _at_work.setdefault(runtime, {})
    work = at_work[me.user_id] = _Work()
    try:
        export = await asyncio.to_thread(ExportFile, file)
        row = Import(id=work.import_id, user_id=me.user_id, source=export.source, file_name=clean(name)[:500])
        row.counts = Counts().model_dump()
        async with runtime.db.write() as session:
            session.add(row)
    except BaseException as error:
        del at_work[me.user_id]
        file.close()
        if isinstance(error, Damaged):
            raise invalid(str(error)) from None
        raise
    runtime.jobs.soon(_work_through(runtime, me, export, work))
    return row


async def _work_through(runtime: Runtime, me: Identity, export: ExportFile, work: _Work) -> None:
    writer = _Writer(runtime, me, export, work.import_id)
    batches = _batches(export.records())
    try:
        while not work.stopped and (batch := await asyncio.to_thread(next, batches, None)):
            await writer.write(batch)
        await writer.finish()
    except Damaged as damage:
        await writer.finish(str(damage))
    except Exception as error:
        logger.exception("An import failed")
        await writer.finish(FULL if is_full_disk(error) else CRASHED)
    finally:
        export.close()
        del _at_work[runtime][me.user_id]
        work.ended.set()
        runtime.jobs.soon(files.resume(runtime))  # reads the files that came along


async def listed(runtime: Runtime, me: Identity) -> list[Import]:
    """Newest first."""
    query = select(Import).where(Import.user_id == me.user_id).order_by(Import.created_at.desc())
    before = _at_work_for(runtime, me)
    async with runtime.db.read() as session:
        rows = list(await session.scalars(query))
    return [_as_it_is(row, before | _at_work_for(runtime, me)) for row in rows]


async def one(runtime: Runtime, me: Identity, import_id: uuid.UUID) -> Import:
    before = _at_work_for(runtime, me)
    async with runtime.db.read() as session:
        row = await session.get(Import, import_id)
    if row is None or row.user_id != me.user_id:
        raise not_found("import")
    return _as_it_is(row, before | _at_work_for(runtime, me))


def _at_work_for(runtime: Runtime, me: Identity) -> set[uuid.UUID]:
    """Asked before and after reading a row: one that ended or began in between was not cut off."""
    work = _at_work.get(runtime, {}).get(me.user_id)
    return {work.import_id} if work else set()


def _as_it_is(row: Import, at_work: set[uuid.UUID]) -> Import:
    """The row still says "working" when Podium was closed in the middle."""
    if row.counts.get("state") == "working" and row.id not in at_work:
        row.counts = row.counts | {"state": "failed", "error": CLOSED}
    return row


async def remove(runtime: Runtime, me: Identity, import_id: uuid.UUID) -> None:
    """Delete the chats that came with an import, and their files. An import that is still at work ends first."""
    await one(runtime, me, import_id)
    work = _at_work.get(runtime, {}).get(me.user_id)
    if work and work.import_id == import_id:
        work.stopped = True
        await work.ended.wait()
    some = select(Conversation.id).where(Conversation.import_id == import_id).limit(CHATS_REMOVED_AT_ONCE)
    while True:
        async with runtime.db.read() as session:
            ids = set(await session.scalars(some))
        if not ids:
            break
        for run in runtime.runs.active(me):
            if run.chat.id in ids:
                run.stop()
        await files.delete_with_contents(runtime, File.conversation_id.in_(ids))
        async with runtime.db.write() as session:
            await session.execute(delete(Conversation).where(Conversation.id.in_(ids)))
    async with runtime.db.write() as session:
        await session.execute(delete(Import).where(Import.id == import_id))


# ---- writing ----


class _Ids:
    """Which id each thing gets. It keeps the one it has, so chats can travel between two Podiums and back.

    Where something else has that id already, it gets another, and the same one every time. ChatGPT gives
    the messages of a branched chat the ids of the first one, and two people can import the same file.
    """

    def __init__(self, user_id: str):
        self._user_id = user_id
        self._owners: dict[uuid.UUID, Any] = {}

    def wanted(self, of: str, key: str) -> tuple[uuid.UUID, uuid.UUID]:
        """`of`: where the key comes from, for example the chat of a message."""
        try:
            own = uuid.UUID(key)
        except ValueError:
            own = uuid.uuid5(uuid.NAMESPACE_URL, clean(f"{of}/{key}"))
        return own, uuid.uuid5(uuid.NAMESPACE_URL, clean(f"{self._user_id}/{of}/{key}"))

    async def look_up(self, session: AsyncSession, id: Any, owner: Any, things: Iterable[tuple[str, str]]) -> None:
        """Learn which of these exist. `owner` is the column that says what a row belongs to."""
        wanted = {id for of, key in things for id in self.wanted(of, key)}
        for some in batched(wanted, IDS_AT_ONCE):
            rows = await session.execute(select(id, owner).where(id.in_(some)))
            self._owners |= {id: owner for id, owner in rows}

    def here(self, of: str, key: str, owner: Any) -> uuid.UUID | None:
        return next((id for id in self.wanted(of, key) if self._owners.get(id) == owner), None)

    def new(self, of: str, key: str, owner: Any) -> uuid.UUID:
        own, other = self.wanted(of, key)
        id = other if own in self._owners else own
        self._owners[id] = owner
        return id


@dataclass
class _Arrival:
    """A chat from the file, compared with what is here."""

    record: ChatRecord
    origin: str
    here: Conversation | None  # the same chat, from an earlier import or because it was written here
    id: uuid.UUID
    project_id: uuid.UUID | None
    moments: dict[str, datetime]  # when each message was written, parents first
    ids: dict[str, uuid.UUID]  # of all its messages
    leaf_id: uuid.UUID
    new: list[MessageRecord]
    files: dict[str, uuid.UUID]  # of those the new messages show
    new_files: list[FileRecord]


class _Writer:
    """Puts what was read into the database, and counts."""

    def __init__(self, runtime: Runtime, me: Identity, export: ExportFile, import_id: uuid.UUID):
        self._runtime = runtime
        self._me = me
        self._export = export
        self._import_id = import_id
        self._counts = Counts()
        self._offers: list[Offer] = []
        self._library_files: dict[str, uuid.UUID] = {}  # chats can show these, too

    async def write(self, batch: LibraryRecord | list[ChatRecord | None]) -> None:
        if isinstance(batch, LibraryRecord):
            await self._write_library(batch)
        else:
            await self._write_chats(batch)

    async def finish(self, error: str | None = None) -> None:
        self._counts.state, self._counts.error = "failed" if error else "done", error
        async with self._runtime.db.write() as session:
            await self._save_counts(session)

    async def _save_counts(self, session: AsyncSession) -> None:
        counts = self._counts.model_dump() | {"offers": [offer.model_dump(mode="json") for offer in self._offers]}
        await session.execute(update(Import).where(Import.id == self._import_id).values(counts=clean(counts)))

    # ---- chats ----

    async def _write_chats(self, batch: list[ChatRecord | None]) -> None:
        arrivals = await self._compare([record for record in batch if record and record.messages])
        news = [arrival for arrival in arrivals if arrival.new]
        new_files = [(chat, file) for chat in news for file in chat.new_files]
        found = [(file, await self._store(file, chat.files[file.id], chat_id=chat.id)) for chat, file in new_files]
        stored = [(file, row) for file, row in found if row]
        file_rows = {row["id"]: row for _, row in stored}
        chat_rows, message_rows = await asyncio.to_thread(self._rows, news, file_rows)

        self._counts.unreadable += batch.count(None)
        self._counts.skipped += len(batch) - len(news)
        self._counts.chats += len(news)
        self._counts.messages += len(message_rows)
        self._counts.files += len(file_rows)
        async with self._runtime.db.write() as session:
            await _insert(session, Conversation, chat_rows)
            await self._insert_files(session, stored)
            await _insert(session, Message, message_rows)
            for arrival in news:
                if arrival.here:
                    await _go_on(session, arrival.here, arrival)
            await self._save_counts(session)

    async def _compare(self, records: list[ChatRecord]) -> list[_Arrival]:
        ids = _Ids(self._me.user_id)
        chats_read = [(_origin(record), record) for record in records]
        async with self._runtime.db.read() as session:
            here = await self._chats_here(session, [origin for origin, _ in chats_read])
            places = [("chats", _id_there(origin)) for origin, _ in chats_read]
            await ids.look_up(session, Conversation.id, Conversation.origin, places)
            messages = [(origin, message.id) for origin, record in chats_read for message in record.messages]
            await ids.look_up(session, Message.id, Message.conversation_id, messages)
            shown = [(origin, file.id) for origin, record in chats_read for file in record.files]
            await ids.look_up(session, File.id, File.conversation_id, shown)
            projects = [("projects", record.project) for record in records if record.project]
            await ids.look_up(session, Project.id, Project.user_id, projects)
        return [self._arrival(ids, origin, record, here.get(origin)) for origin, record in chats_read]

    async def _chats_here(self, session: AsyncSession, origins: list[str]) -> dict[str, Conversation]:
        """By origin. A chat that was written here has none, but its export carries its id."""
        written_here = [_uuid(_id_there(origin)) for origin in origins if origin.startswith(f"{FORMAT}:")]
        same = or_(
            Conversation.origin.in_(origins),
            Conversation.origin.is_(None) & Conversation.id.in_(filter(None, written_here)),
        )
        found = await session.scalars(select(Conversation).where(Conversation.user_id == self._me.user_id, same))
        return {chat.origin or f"{FORMAT}:{chat.id}": chat for chat in found}

    def _arrival(self, ids: _Ids, origin: str, record: ChatRecord, here: Conversation | None) -> _Arrival:
        id = here.id if here else ids.new("chats", _id_there(origin), origin)
        messages = _parents_first(record.messages)
        known = {message.id: found for message in messages if (found := ids.here(origin, message.id, id))}
        new = [message for message in messages if message.id not in known]
        places = known | {message.id: ids.new(origin, message.id, id) for message in new}
        moments = _moments(record, messages)
        newest = max(reversed(moments), key=moments.__getitem__)

        shown = {key for message in new for key in _files_in(message)}
        files_shown = {file.id: file for file in record.files if file.id in shown}
        known_files = {key: found for key in files_shown if (found := ids.here(origin, key, id))}
        new_files = [file for key, file in files_shown.items() if key not in known_files]
        return _Arrival(
            record=record,
            origin=origin,
            here=here,
            id=id,
            project_id=ids.here("projects", record.project, self._me.user_id) if record.project else None,
            moments=moments,
            ids=places,
            leaf_id=places.get(record.leaf or "", places[newest]),
            new=new,
            files=known_files | {file.id: ids.new(origin, file.id, id) for file in new_files},
            new_files=new_files,
        )

    async def _store(self, file: FileRecord, id: uuid.UUID, *, chat_id=None, project_id=None) -> dict | None:
        """The row of a file whose contents are in the storage now. None when the export does not have them."""
        found = await asyncio.to_thread(self._look_at, file)
        if found is None:
            return None
        data, kind, mime = found
        row = {
            "id": id,
            "user_id": self._me.user_id,
            "conversation_id": chat_id,
            "project_id": project_id,
            "name": files.tidy_name(file.name) or "File",
            "mime": mime[:200],
            "kind": kind,
            "size": len(data),
            "storage_path": await self._runtime.storage.put(self._me.user_id, data),
            "status": "ready" if kind == "image" else "processing",  # the others are read for their text
            "created_at": file.created_at or now(),
        }
        return clean(row)

    async def _insert_files(self, session: AsyncSession, stored: list[tuple[FileRecord, dict]]) -> None:
        for file, row in sorted(stored, key=lambda pair: pair[1]["storage_path"]):  # two imports never wait in a circle
            await files.claim(session, row["storage_path"])
            if not await self._runtime.storage.holds(row["storage_path"]):  # the last file with it was just deleted
                data, *_ = await asyncio.to_thread(self._look_at, file)
                await self._runtime.storage.put(self._me.user_id, data)
        await _insert(session, File, [row for _, row in stored])

    def _look_at(self, file: FileRecord) -> tuple[bytes, str, str] | None:
        """Its contents and what they are, because a name can say anything."""
        data = self._export.contents(file.path) if file.text is None else file.text.encode(errors="replace")
        return None if data is None else (data, *extract.recognise(data, file.name))

    def _rows(self, arrivals: list[_Arrival], file_rows: dict[uuid.UUID, dict]) -> tuple[list[dict], list[dict]]:
        """Of the new chats and the new messages."""
        chat_rows = [self._chat_row(arrival) for arrival in arrivals if not arrival.here]
        message_rows = [
            self._message_row(arrival, message, file_rows) for arrival in arrivals for message in arrival.new
        ]
        return clean(chat_rows), clean(message_rows)

    def _chat_row(self, arrival: _Arrival) -> dict:
        record = arrival.record
        title = record.title or chats.title_from(plain_text([part.model_dump() for part in arrival.new[0].parts]))
        return {
            "id": arrival.id,
            "user_id": self._me.user_id,
            "project_id": arrival.project_id,
            "title": title and title[:500],
            "named_by_user": record.named_by_user,
            "settings": record.settings.model_dump(mode="json", exclude_none=True) | {"titled": bool(title)},
            "leaf_id": arrival.leaf_id,
            "pinned_at": record.pinned_at,
            "archived_at": record.archived_at,
            "memories_at": now(),  # it is not read for memories, because somebody else may have written it
            "import_id": self._import_id,
            "origin": arrival.origin,
            "created_at": record.created_at or min(arrival.moments.values()),
            "updated_at": record.updated_at or max(arrival.moments.values()),
        }

    def _message_row(self, arrival: _Arrival, message: MessageRecord, file_rows: dict[uuid.UUID, dict]) -> dict:
        parts = [self._part(arrival, part.model_dump(mode="json"), file_rows) for part in message.parts]
        about = {name: getattr(message, name) for name in ("model", "usage", "error")}
        return {
            "id": arrival.ids[message.id],
            "conversation_id": arrival.id,
            "parent_id": arrival.ids[message.parent] if message.parent else None,
            "user_id": self._me.user_id,
            "role": message.role,
            "status": message.status,
            "parts": parts,
            "content": plain_text(parts),
            **{name: value and value.model_dump(mode="json") for name, value in about.items()},
            "created_at": arrival.moments[message.id],
            "finished_at": message.finished_at,
        }

    def _part(self, arrival: _Arrival, part: dict, file_rows: dict[uuid.UUID, dict]) -> dict:
        """The part with the ids that files and messages have here."""
        if part["type"] == "file":
            id = (self._library_files | arrival.files).get(part["file_id"])
            row = file_rows.get(id, {})
            here = {name: row[name] for name in ("mime", "kind", "size") if row}
            return part | here | {"file_id": str(id)} if id else part
        if part["type"] == "tool":
            return part | {"files": [self._part(arrival, file, file_rows) for file in part["files"]]}
        if part["type"] == "quote":
            id = arrival.ids.get(part["message_id"] or "")
            return part | {"message_id": str(id) if id else None}
        return part

    # ---- what belongs to no chat ----

    async def _write_library(self, library: LibraryRecord) -> None:
        await self._offer_settings(library.settings)
        await self._write_prompts(library.prompts)
        await self._write_skills(library.skills)
        projects = await self._write_projects(library.projects)
        in_projects = [(file, projects[project.id]) for project in library.projects for file in project.files]
        await self._write_files([*((file, None) for file in library.files), *in_projects])
        await self._write_memories(library.memories)

    async def _offer_settings(self, read: dict) -> None:
        async with self._runtime.db.read() as session:
            chosen = await user_settings.load(session, self._me.user_id)
        if isinstance(ui := read.get("ui"), dict):  # "own" switches on programs in the person's folder
            read = read | {"ui": {name: value for name, value in ui.items() if name != "own"}}
        for name in OFFERED_SETTINGS:
            if read.get(name) not in (None, "", {}) and _changes(chosen, name, read[name]):
                self._offers.append(Offer(kind="settings", name=name, change={name: read[name]}))

    async def _write_prompts(self, prompts: list[PromptRecord]) -> None:
        new = await self._with_free_names(Prompt, prompts)
        rows = [self._row(prompt, content=prompt.content) for prompt in new]
        self._counts.prompts = len(rows)
        async with self._runtime.db.write() as session:
            await _insert(session, Prompt, rows)

    async def _write_skills(self, skills: list[SkillRecord]) -> None:
        """Switched off, because the model would load them by itself."""
        rows = []
        for skill in await self._with_free_names(Skill, skills):
            # On one line, because descriptions stand in a list when a model gets them.
            about = {
                "description": " ".join(skill.description.split())[:1024],
                "body": skill.body,
                "files": skill.files,
            }
            rows.append(self._row(skill, **about, enabled=False))
            if skill.enabled:
                change = {"enabled": True}
                self._offers.append(Offer(kind="skill", id=rows[-1]["id"], name=skill.name, change=change))
        self._counts.skills = len(rows)
        async with self._runtime.db.write() as session:
            await _insert(session, Skill, rows)

    async def _with_free_names(self, table: type[Prompt | Skill], records: list) -> list:
        """The ones whose name can be typed after a slash, and is not taken here."""
        async with self._runtime.db.read() as session:
            taken = set(await session.scalars(select(table.name).where(table.user_id == self._me.user_id)))
        free = {one.name: one for one in records if _NAME.fullmatch(one.name) and one.name not in taken}
        return list(free.values())

    async def _write_projects(self, projects: list[ProjectRecord]) -> dict[str, uuid.UUID]:
        """New ones have no instructions yet, because those are told to every chat in them."""
        me, ids = self._me.user_id, _Ids(self._me.user_id)
        async with self._runtime.db.read() as session:
            await ids.look_up(session, Project.id, Project.user_id, [("projects", project.id) for project in projects])
            known = await session.execute(select(Project.id, Project.instructions).where(Project.user_id == me))
        instructions = {id: written for id, written in known}
        places, rows = {}, []
        for project in projects:
            id = ids.here("projects", project.id, me)
            if id is None:
                id = ids.new("projects", project.id, me)
                rows.append(self._row(project, id=id, name=project.name[:200], pinned_at=project.pinned_at))
            places[project.id] = id
            if project.instructions and project.instructions != instructions.get(id):
                change = {"instructions": project.instructions}
                self._offers.append(Offer(kind="project", id=id, name=project.name, change=change))
        self._counts.projects = len(rows)
        async with self._runtime.db.write() as session:
            await _insert(session, Project, rows)
        return places

    def _row(self, record: ProjectRecord | PromptRecord | SkillRecord, **more) -> dict:
        moments = {name: getattr(record, name) or now() for name in ("created_at", "updated_at")}
        return clean({"id": new_id(), "user_id": self._me.user_id, "name": record.name, **moments, **more})

    async def _write_files(self, found: list[tuple[FileRecord, uuid.UUID | None]]) -> None:
        """Of the library, and of projects."""
        me, ids = self._me.user_id, _Ids(self._me.user_id)
        async with self._runtime.db.read() as session:
            await ids.look_up(session, File.id, File.user_id, [("files", file.id) for file, _ in found])
        stored = []
        for file, project_id in found:
            id = ids.here("files", file.id, me)
            if id is None:
                row = await self._store(file, ids.new("files", file.id, me), project_id=project_id)
                if row is None:
                    continue
                stored.append((file, row))
                id = row["id"]
            self._library_files[file.id] = id
        self._counts.files += len(stored)
        async with self._runtime.db.write() as session:
            await self._insert_files(session, stored)

    async def _write_memories(self, records: list[MemoryRecord]) -> None:
        waiting = set()
        for record in records:
            category = record.category if record.category in get_args(memories.Category) else "fact"
            for content in _short_enough(record.content):
                memory = await memories.save(
                    self._runtime, self._me, content, category, origin=APPS[self._export.source], waiting=True
                )
                if memories.is_waiting(memory):
                    waiting.add(memory.id)
        self._counts.memories = len(waiting)


async def _insert(session: AsyncSession, table: type, rows: list[dict]) -> None:
    if rows:
        await session.execute(insert(table), rows)


async def _go_on(session: AsyncSession, chat: Conversation, arrival: _Arrival) -> None:
    """A chat that is here shows what is new, unless the person went on with it here."""
    values = {"updated_at": max(chat.updated_at, _last_change(arrival)), "memories_at": now()}
    if chat.leaf_id in arrival.ids.values():
        values["leaf_id"] = arrival.leaf_id
    unchanged = Conversation.id == chat.id, Conversation.leaf_id == chat.leaf_id
    await session.execute(update(Conversation).where(*unchanged).values(values))


def _last_change(arrival: _Arrival) -> datetime:
    return arrival.record.updated_at or max(arrival.moments.values())


def _parents_first(messages: list[MessageRecord]) -> list[MessageRecord]:
    """A row can only point to one that exists. An unknown parent is none, and a circle is cut open."""
    by_id = {message.id: message for message in messages}
    ordered: dict[str, MessageRecord] = {}
    for message in by_id.values():
        path: dict[str, MessageRecord] = {}
        while message and message.id not in ordered and message.id not in path:
            path[message.id] = message
            message = by_id.get(message.parent or "")
        for id, found in reversed(path.items()):
            found.parent = found.parent if found.parent in ordered else None
            ordered[id] = found
    return list(ordered.values())


def _moments(chat: ChatRecord, messages: list[MessageRecord]) -> dict[str, datetime]:
    """When each message was written. One without a date counts as written with the one before it."""
    start = chat.created_at or chat.updated_at or now()
    moments: dict[str, datetime] = {}
    for message in messages:
        moments[message.id] = message.created_at or moments.get(message.parent or "", start)
    return moments


def _files_in(message: MessageRecord) -> list[str]:
    in_parts = [part for part in message.parts if part.type == "file"]
    in_tools = [file for part in message.parts if part.type == "tool" for file in part.files]
    return [str(file.file_id) for file in in_parts + in_tools]


def _origin(chat: ChatRecord) -> str:
    """The app a chat is from and its id there. A longer one than the column takes is cut in a way that stays unique."""
    origin = clean(chat.origin or f"{FORMAT}:{chat.id}")
    return origin if len(origin) <= 200 else f"{origin[:100]}:{uuid.uuid5(uuid.NAMESPACE_URL, origin)}"


def _id_there(origin: str) -> str:
    return origin.partition(":")[2]


def _uuid(text: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(text)
    except ValueError:
        return None


def _changes(chosen: UserSettings, name: str, value: Any) -> bool:
    """Whether a setting would be another one than now. False also for a value that no Podium wrote."""
    try:
        wanted = getattr(UserSettings(**{name: value}), name)
    except ValidationError:
        return False
    current = getattr(chosen, name)
    return (current | wanted if name == "ui" else wanted) != current


def _short_enough(text: str) -> list[str]:
    """Claude remembers in whole paragraphs, and a memory here is a sentence or two."""
    pieces: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(clean(text).split())):
        for part in textwrap.wrap(sentence, memories.LONGEST):
            if pieces and len(pieces[-1]) + len(part) < memories.LONGEST:
                pieces[-1] += f" {part}"
            else:
                pieces.append(part)
    return pieces
