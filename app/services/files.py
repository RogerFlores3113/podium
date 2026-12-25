"""Files people attach, files tools make, and what a model gets to see of them.

A new file is stored at once and read in the background. The row says how far that is, so what a
restart interrupts is found again by the next round.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import Iterable
from contextlib import nullcontext, suppress
from itertools import batched
from unicodedata import normalize
from weakref import WeakKeyDictionary

from sqlalchemy import ColumnElement, Uuid, bindparam, delete, func, insert, literal, or_, select, text
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.auth import Identity
from app.config import settings
from app.db import new_id, now
from app.errors import Problem, invalid, not_found
from app.models import Chunk, Conversation, File, Project
from app.providers.base import Block, Image, ModelInfo, Pdf, Text, framed
from app.runs import tokens
from app.runtime import Runtime
from app.services import chunks, embeddings, extract, guests

logger = logging.getLogger(__name__)

PAUSE = 60  # seconds between two looks for files that were not read to the end
LOST = 24 * 3600  # seconds
PATIENCE = 60  # seconds a message waits for a file that is still being read
MOST_LOCAL, MOST_HOSTED = 100_000_000, 20_000_000  # bytes of one file
PROJECT_FILES = 200
AT_ONCE = 500  # passages written in one go. Everybody else who writes waits for that long
LONGEST_NAME = 200

FAIR_SHARE = 0.25  # of a model's context, for the text of one file
PDF_SHARE = 0.5  # a PDF as it is costs far more than its text, but shows the model its pictures
ALL_FILES = 0.6  # the most that all files of one message take together
SMALLEST_SHARE = 8_000  # tokens, where the model can read that much
USUAL_CONTEXT = 128_000  # for models nobody knows the context of
MOST_PER_TOKEN = 8  # characters. Hardly any text has more, so a long one need not be counted to its end
PDF_BYTES = 22_000_000  # Anthropic takes 32 MB, and a file is a third larger on its way there
PDF_PAGES, PDF_PAGES_OF_LARGE = 100, 600  # the second for models that read a million tokens

NOT_READ = "Podium could not read this file. Delete it and add it again."
GONE = "The contents of this file are missing from Podium's storage. Delete it and add it again."

_TYPE = re.compile(r"[a-z0-9.+-]+/[a-z0-9.+-]+")
_at_work: dict[uuid.UUID, asyncio.Event] = {}  # files being read right now, with the sign that it is over
# Large files in memory at the same time. One for each event loop, as in extract.py.
_places: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


def largest() -> int:
    """Bytes one file may have."""
    return MOST_HOSTED if settings.hosted else MOST_LOCAL


def kind_of(mime: str) -> str:
    """The five kinds the interface and the models tell apart."""
    if mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
        return "image"
    if mime == "application/pdf":
        return "pdf"
    if mime.startswith("audio/"):
        return "audio"
    if mime.startswith("text/") or mime in ("application/json", "application/xml", "application/javascript"):
        return "text"
    return "other"


def as_part(file: File) -> dict:
    """How a message refers to a file. Name and size stay readable after the file is deleted."""
    about = {"name": file.name, "mime": file.mime, "kind": file.kind, "size": file.size}
    return {"type": "file", "file_id": str(file.id), **about}


# ---- finding ----


async def get_file(session: AsyncSession, user_id: str, file_id: uuid.UUID, hold: bool = False) -> File:
    """With `hold` nobody else can hold, change or delete it until this transaction ends."""
    file = await session.get(File, file_id, with_for_update=hold or None)
    if file is None or file.user_id != user_id:
        raise not_found("file")
    return file


async def get_files(session: AsyncSession, user_id: str, file_ids: list[uuid.UUID]) -> dict[uuid.UUID, File]:
    """The person's own files among these ids. Deleted ones are simply not in the answer."""
    if not file_ids:
        return {}
    rows = await session.scalars(select(File).where(File.id.in_(file_ids), File.user_id == user_id))
    return {file.id: file for file in rows}


async def everywhere(session: AsyncSession, user_id: str, text: str = "", in_chats: bool = False) -> list[uuid.UUID]:
    """All files of the person with this in their names, newest first. The same one in several places counts once,
    where it came last."""
    rows = await session.execute(ALL_BY_NAME, {"user": user_id})
    wanted = normalize("NFC", text).strip().casefold()
    found: dict[tuple[str, str], uuid.UUID] = {}
    for file_id, name, contents, chat_id in rows:
        if wanted in name.casefold() and (chat_id or not in_chats):
            found.setdefault((contents, name), file_id)
    return list(found.values())


async def bring_along(session: AsyncSession, chat: Conversation, attached: Iterable[File]) -> None:
    """Files that came into another chat which never got a message belong to the chat they are sent in."""
    elsewhere = {file.conversation_id for file in attached} - {None, chat.id}
    if not elsewhere:
        return
    begun = select(Conversation.id).where(Conversation.id.in_(elsewhere), Conversation.leaf_id.is_not(None))
    waiting = elsewhere - set(await session.scalars(begun))
    for file in attached:
        if file.conversation_id in waiting:
            file.conversation_id = chat.id


_IN_REACH = (
    File.user_id == bindparam("user"),
    or_(
        File.conversation_id == bindparam("chat"),
        File.project_id == bindparam("project"),
        File.conversation_id.is_(None) & File.project_id.is_(None),
    ),
)
_READABLE = (*_IN_REACH, File.text.is_not(None) | (File.status == "processing"))
_NEWEST_FIRST = select(File).order_by(File.created_at.desc()).options(defer(File.text, raiseload=True))
ONE_READABLE = select(File.id).where(*_READABLE).limit(1)
ALL_READABLE = _NEWEST_FIRST.where(*_READABLE)
ALL_PICTURES = _NEWEST_FIRST.where(*_IN_REACH, File.kind == "image")
ALL_IN_REACH = _NEWEST_FIRST.where(*_IN_REACH)
ALL_BY_NAME = (
    select(File.id, File.name, File.storage_path, File.conversation_id)
    .outerjoin(Conversation, File.conversation_id == Conversation.id)
    .where(
        File.user_id == bindparam("user"),
        # Not of chats that nobody lists: temporary ones, and those that a file has opened before the first message.
        File.conversation_id.is_(None) | (Conversation.leaf_id.is_not(None) & ~Conversation.temporary),
    )
    .order_by(File.created_at.desc())
)


async def readable(session: AsyncSession, user_id: str, chat: Conversation) -> list[File]:
    """What a model can search and read in this chat: the chat's own files, then its project's, then the library's,
    each with the newest first. Files that are still being read count, for they may turn out to have a text.

    They come without their texts, which can be many megabytes. Get one with get_file to read it."""
    return _closest_first(await session.scalars(ALL_READABLE, _where(user_id, chat)))


async def pictures(session: AsyncSession, user_id: str, chat: Conversation) -> list[File]:
    """What a model can change or go by, in the same order."""
    return _closest_first(await session.scalars(ALL_PICTURES, _where(user_id, chat)))


async def in_reach(session: AsyncSession, user_id: str, chat: Conversation) -> list[File]:
    """All of them, also those that no model can read. In the same order."""
    return _closest_first(await session.scalars(ALL_IN_REACH, _where(user_id, chat)))


async def is_any_readable(session: AsyncSession, user_id: str, chat: Conversation) -> bool:
    """The same question for every message of every chat, so it does not look at a whole library."""
    return await session.scalar(ONE_READABLE, _where(user_id, chat)) is not None


def _closest_first(rows: Iterable[File]) -> list[File]:
    return sorted(rows, key=lambda file: (file.conversation_id is None, file.project_id is None))


def _where(user_id: str, chat: Conversation) -> dict:
    return {"user": user_id, "chat": chat.id, "project": chat.project_id}


# ---- adding and changing ----


async def add(
    runtime: Runtime,
    user_id: str,
    name: str,
    data: bytes,
    *,
    chat_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
) -> File:
    """Store what a person uploads: into a chat, a project, or the library. It is read in the background."""
    if not data:
        raise invalid(extract.EMPTY)
    name = tidy_name(name) or "file"
    kind, mime = extract.recognise(data, name)
    place = {"conversation_id": chat_id, "project_id": project_id}
    return await _store(runtime, user_id, name, kind, mime, data, place, opens_chat=chat_id is not None)


async def keep(runtime: Runtime, user_id: str, chat_id: uuid.UUID, name: str, mime: str, data: bytes) -> File:
    """Store a file that a model or tool made, as part of the chat."""
    mime = mime.partition(";")[0].strip().lower()
    if not _TYPE.fullmatch(mime):  # servers send anything, and this one goes into a header later
        mime = extract.UNKNOWN
    return await _store(
        runtime, user_id, tidy_name(name) or "file", kind_of(mime), mime, data, {"conversation_id": chat_id}
    )


async def reaches(session: AsyncSession, chat_id: uuid.UUID, file: File) -> bool:
    """Whether the file is the chat's own, its project's, or in the library."""
    if file.project_id:
        return file.project_id == await session.scalar(
            select(Conversation.project_id).where(Conversation.id == chat_id)
        )
    return file.conversation_id in (None, chat_id)


async def copy_into_chat(session: AsyncSession, file: File, chat_id: uuid.UUID) -> File:
    """A file goes with the chat it belongs to, so another chat that uses it needs its own. One is enough."""
    await _open_chat(session, file.user_id, chat_id)
    same = (File.conversation_id == chat_id, File.storage_path == file.storage_path, File.name == file.name)
    if copied := await session.scalar(select(File).where(*same).limit(1)):
        return copied
    return await copy(session, file, conversation_id=chat_id, project_id=None, created_at=now())


async def copy(session: AsyncSession, file: File, **changes) -> File:
    """A new row and its passages for the same contents. The caller holds the file."""
    await guests.check_room(session, file.user_id, file.size)
    values = {column.key: getattr(file, column.key) for column in File.__table__.columns}
    new = File(**values | {"id": new_id()} | changes)
    session.add(new)
    await session.flush()
    columns = [Chunk.user_id, Chunk.content, Chunk.chunk_index, Chunk.page, Chunk.embedding, Chunk.embedding_model]
    passages = select(literal(new.id, Uuid), *columns).where(Chunk.file_id == file.id).order_by(Chunk.id)
    await session.execute(insert(Chunk).from_select(["file_id", *(column.key for column in columns)], passages))
    return new


async def change(session: AsyncSession, user_id: str, file_id: uuid.UUID, changes: dict) -> None:
    """What is in `changes`: `name`, and `project_id`, where None means the library. A file that is moved out of
    a chat stays visible there."""
    file = await get_file(session, user_id, file_id)
    if "name" in changes:
        file.name = tidy_name(changes["name"] or "")
        if not file.name:
            raise invalid("Give the file a name.")
    if "project_id" in changes:
        project_id = changes["project_id"]
        if project_id and project_id != file.project_id:
            await _check_project(session, user_id, project_id)
        file.project_id, file.conversation_id = project_id, None


async def delete_with_contents(runtime: Runtime, which: ColumnElement[bool]) -> None:
    """Delete the files that match, and their contents where no other file shares them. One after the other, because
    a long file has many passages, and nobody else can write until they are gone."""
    async with runtime.db.read() as session:
        ids = list(await session.scalars(select(File.id).where(which)))
    for file_id in ids:
        async with runtime.db.write() as session:
            path = await session.scalar(select(File.storage_path).where(File.id == file_id, which))
            if path is not None:
                await claim(session, path)
                await session.execute(delete(File).where(File.id == file_id))
                await _delete_if_unused(runtime, session, path)


async def delete_lost_contents(runtime: Runtime) -> None:
    """Contents that no file names, because Podium was killed between storing the one and saving the other. Those of
    the last day are left alone: an import can still be at work."""
    for paths in batched(await runtime.storage.older_than(LOST), 500, strict=False):
        async with runtime.db.read() as session:
            named = set(await session.scalars(select(File.storage_path).where(File.storage_path.in_(paths))))
        for path in set(paths) - named:
            async with runtime.db.write() as session:
                await claim(session, path)
                await _delete_if_unused(runtime, session, path)


def tidy_name(name: str) -> str:
    """Without folders and without signs nobody sees. The end stays, because it says what kind of file it is.

    A Mac can write é as two signs. Models write one, and have to find the file by its name."""
    last = normalize("NFC", name).replace("\\", "/").rstrip("/").rpartition("/")[2]
    visible = "".join(sign for sign in " ".join(last.split()) if sign.isprintable())
    return visible.strip()[-LONGEST_NAME:]


async def _store(
    runtime: Runtime,
    user_id: str,
    name: str,
    kind: str,
    mime: str,
    data: bytes,
    place: dict[str, uuid.UUID | None],
    opens_chat: bool = False,
) -> File:
    path = await runtime.storage.put(user_id, data)
    file = File(
        user_id=user_id,
        name=name,
        kind=kind,
        mime=mime[:200],
        size=len(data),
        storage_path=path,
        status="ready" if kind == "image" else "processing",
        **place,
    )
    try:
        async with runtime.db.write() as session:
            if opens_chat:
                await _open_chat(session, user_id, file.conversation_id)
            if file.project_id:
                await _check_project(session, user_id, file.project_id)
            await claim(session, path)
            if not await runtime.storage.holds(path):  # the last file that shared them was deleted a moment ago
                await runtime.storage.put(user_id, data)
            await guests.check_room(session, user_id, len(data))
            session.add(file)
    except Exception:
        async with runtime.db.write() as session:
            await claim(session, path)
            await _delete_if_unused(runtime, session, path)
        raise
    if file.status == "processing":
        _start(runtime, file.id)
    return file


async def claim(session: AsyncSession, path: str) -> None:
    """Until this transaction ends, no other one adds or deletes a file with these contents."""
    await session.connection()  # begins it now and not with the first change. SQLite has only one writer at a time
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:path, 0))"), {"path": path})


async def _delete_if_unused(runtime: Runtime, session: AsyncSession, path: str) -> None:
    """Contents that were claimed before."""
    if await session.scalar(select(File.id).where(File.storage_path == path).limit(1)) is None:
        await runtime.storage.delete(path)


async def _open_chat(session: AsyncSession, user_id: str, chat_id: uuid.UUID) -> None:
    """A file can come before the first message. Several can come at the same time, so the first one wins."""
    dialect = sqlite if session.get_bind().dialect.name == "sqlite" else postgresql
    new = dialect.insert(Conversation).values(id=chat_id, user_id=user_id)
    await session.execute(new.on_conflict_do_nothing(index_elements=["id"]))
    if await session.scalar(select(Conversation.user_id).where(Conversation.id == chat_id)) != user_id:
        raise not_found("chat")


async def _check_project(session: AsyncSession, user_id: str, project_id: uuid.UUID) -> None:
    """That it is the person's own, and has room for one more file."""
    project = await session.get(Project, project_id, with_for_update=True)  # two at once would both see the last place
    if project is None or project.user_id != user_id:
        raise not_found("project")
    count = await session.scalar(select(func.count(File.id)).where(File.project_id == project_id))
    if count >= PROJECT_FILES:
        message = f"A project holds up to {PROJECT_FILES} files. Delete some first, or put this one into the library."
        raise Problem(409, "project_full", message)


# ---- reading in the background ----


def begin(runtime: Runtime) -> None:
    """Picks up what a restart interrupted and what an import left to be read, now and every minute."""
    runtime.jobs.every(PAUSE, lambda: resume(runtime))


async def resume(runtime: Runtime) -> None:
    """One round. Only a few files at a time, because each of them is held in memory."""
    waiting = select(File.id).where(File.status == "processing").order_by(File.created_at)
    async with runtime.db.read() as session:
        ids = list(await session.scalars(waiting))
    for some in batched(ids, extract.READERS):
        await asyncio.gather(*(_start(runtime, file_id).wait() for file_id in some))


async def wait_until_read(runtime: Runtime, file: File, seconds: float) -> None:
    """Returns when the file was read, or when the time is over. The row in the database has the outcome."""
    if file.status == "processing":
        with suppress(TimeoutError):
            await asyncio.wait_for(_start(runtime, file.id).wait(), seconds)


def _start(runtime: Runtime, file_id: uuid.UUID) -> asyncio.Event:
    """Has the file read, unless that is happening already. The event is set when it is over."""
    if file_id not in _at_work:
        _at_work[file_id] = asyncio.Event()
        runtime.jobs.soon(_process(runtime, file_id))
    return _at_work[file_id]


async def _process(runtime: Runtime, file_id: uuid.UUID) -> None:
    owner = None
    try:
        owner = await _read_in(runtime, file_id)
    finally:
        _at_work.pop(file_id).set()  # nobody has to wait for the vectors: words find the file already
    if owner:
        await embeddings.complete(runtime, Identity(owner), [file_id])


async def _read_in(runtime: Runtime, file_id: uuid.UUID) -> str | None:
    """Puts text and passages of a file into the database. Returns whose it is when there are any."""
    async with runtime.db.read() as session:
        file = await session.get(File, file_id)
    if file is None or file.status != "processing":
        return None
    # Only as many as are read at the same time, or a hundred waiting ones would all be in memory.
    is_small = 0 < file.size <= extract.SMALL  # files of an older Podium have no size
    async with nullcontext() if is_small else _place():
        about, passages = await _look_into(runtime, file)
    begun = complete = False
    while not complete:
        async with runtime.db.write() as session:
            # Another process can have done the same, and the person can have deleted or renamed the file.
            file = await session.get(File, file_id, with_for_update=True)
            if file is None or file.status != "processing":
                return None
            if not begun:  # files of an older Podium have some, and those that a restart interrupted
                await session.execute(delete(Chunk).where(Chunk.file_id == file_id))
                begun = True
            complete = await _add_passages(session, file, passages)
            if complete:
                for name, value in about.items():
                    setattr(file, name, value)
    return file.user_id if passages else None


def _place() -> asyncio.Semaphore:
    return _places.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(extract.READERS))


async def _add_passages(session: AsyncSession, file: File, passages: list[chunks.Piece]) -> bool:
    """The next few, after those that are there: another process may be adding the same ones. True when that is all."""
    last = await session.scalar(select(func.max(Chunk.chunk_index)).where(Chunk.file_id == file.id))
    start = 0 if last is None else last + 1
    rows = [
        {"content": piece.text, "page": piece.page, "chunk_index": index, "file_id": file.id, "user_id": file.user_id}
        for index, piece in enumerate(passages[start : start + AT_ONCE], start)
    ]
    if rows:
        await session.execute(insert(Chunk), rows)
    return start + len(rows) >= len(passages)


async def _look_into(runtime: Runtime, file: File) -> tuple[dict, list[chunks.Piece]]:
    """What changes in the row, and the passages. A storage that cannot be reached now is tried again later."""
    try:
        data = await runtime.storage.get(file.storage_path)
    except FileNotFoundError:
        return {"status": "error", "error": GONE}, []
    try:
        found = await extract.extract(data, file.name)
        passages = await asyncio.to_thread(chunks.pieces, found.text, found.pages)
    except extract.NoText as scan:  # nothing to search, but not broken either
        return {"status": "ready", "error": str(scan), "page_count": scan.page_count}, []
    except extract.Unreadable as refusal:
        return {"status": "error", "error": str(refusal)}, []
    except Exception:
        logger.exception("Reading a file failed")
        return {"status": "error", "error": NOT_READ}, []
    pages = len(found.pages) if found.pages else None
    about = {"status": "ready", "text": found.text or None, "page_count": pages, "size": len(data)}
    if found.kind != "other" or found.text:  # else what the name or a tool said about the file is all there is
        about |= {"kind": found.kind, "mime": found.mime}
    return about, passages


# ---- for the model ----


async def blocks_for(runtime: Runtime, file: File, model: ModelInfo, among: int = 1) -> list[Block]:
    """The file the way this model reads it best. `among` is how many files its message has: they share the room."""
    if file.status == "processing":
        await wait_until_read(runtime, file, PATIENCE)
        async with runtime.db.read() as session:
            file = await session.get(File, file.id) or file
    if file.status == "processing":
        return [Text(f"[{file.name}: Podium is still reading this file, so its text is not here yet]")]
    if file.status == "error":
        return [Text(f"[{file.name}: this file could not be read. {file.error}]")]
    try:
        if file.kind == "image":
            return await _as_picture(runtime, file, model)
        if file.kind == "pdf" and await asyncio.to_thread(_takes_whole_pdf, file, model, among):
            return [Pdf(await runtime.storage.get(file.storage_path), file.name, file.text or "")]
    except FileNotFoundError:
        return [Text(f"[{file.name}: {GONE}]")]
    return [Text(await asyncio.to_thread(_as_text, file, model, among))]  # counting a book takes a while


def text_of(file: File) -> str:
    """The text of a file for a model. Pages have their numbers, so that it can name them."""
    text = file.text or ""
    if "\f" not in text:
        return text
    return "\n\n".join(f"[Page {number}]\n{page}" for number, page in enumerate(text.split("\f"), 1))


async def _as_picture(runtime: Runtime, file: File, model: ModelInfo) -> list[Block]:
    if model.images is False:
        return [Text(f"[{file.name}: a picture, which this model cannot see]")]
    return [Text(f"[{file.name}]"), Image(await runtime.storage.get(file.storage_path), file.mime)]


def _takes_whole_pdf(file: File, model: ModelInfo, among: int) -> bool:
    """Whether the model reads PDFs, its provider takes one of this size, and the chat still has room beside it."""
    if not model.pdfs or file.size > PDF_BYTES / among:
        return False
    text, context = file.text or "", model.context or USUAL_CONTEXT
    if len(text) > context * MOST_PER_TOKEN:
        return False
    pages = file.page_count or len(text.encode()) // tokens.PDF_PAGE_BYTES + 1  # older files have no count
    if pages > (PDF_PAGES_OF_LARGE if context >= 1_000_000 else PDF_PAGES):
        return False
    return pages * tokens.IMAGE_TOKENS + tokens.of_text(text) <= context * min(PDF_SHARE, ALL_FILES / among)


def _as_text(file: File, model: ModelInfo, among: int) -> str:
    text = text_of(file)
    if not text.strip():
        return f"[{file.name}: this file has no text Podium can read]"
    context = model.context or USUAL_CONTEXT
    room = int(max(context * min(FAIR_SHARE, ALL_FILES / among), min(SMALLEST_SHARE, context / 2 / among)))
    shown = _beginning(text, room)
    whole = framed(file.name, shown)
    if len(shown) == len(text):
        return whole
    note = f"The file {file.name} is too long to be shown whole. "
    note += f"These were the first {len(shown):,} of its {len(text):,} characters."
    if model.tools is not False:
        note += " Find something in the rest with search_files, or read on with read_file."
    return f"{whole}\n[{note}]"


def _beginning(text: str, room: int) -> str:
    """As much of the text as fits into this many tokens."""
    start = text[: room * MOST_PER_TOKEN]
    while (size := tokens.of_text(start)) > room:
        start = chunks.cut(start, int(len(start) * room / size * 0.98))[0]
    return start
