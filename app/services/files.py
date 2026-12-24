"""Files people attach, files tools make, and what a model gets to see of them.

A new file is stored at once and read in the background. The row says how far that is, so what a
restart interrupts is found again by the next round.
"""

import asyncio
import logging
import re
import uuid
from contextlib import suppress
from itertools import batched

from sqlalchemy import ColumnElement, delete, func, insert, or_, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.auth import Identity
from app.config import settings
from app.errors import Problem, invalid, not_found
from app.models import Chunk, Conversation, File, Project
from app.providers.base import Block, Image, ModelInfo, Pdf, Text
from app.runs import tokens
from app.runtime import Runtime
from app.services import chunks, embeddings, extract

logger = logging.getLogger(__name__)

PAUSE = 60  # seconds between two looks for files that were not read to the end
PATIENCE = 60  # seconds a message waits for a file that is still being read
MOST_LOCAL, MOST_HOSTED = 100_000_000, 20_000_000  # bytes of one file
PROJECT_FILES = 200
LONGEST_NAME = 200

FAIR_SHARE = 0.25  # of a model's context, for the text of one file
PDF_SHARE = 0.5  # a PDF as it is costs far more than its text, but shows the model its pictures
ALL_FILES = 0.6  # the most that all files of one message take together
SMALLEST_SHARE = 8_000  # tokens, where the model can read that much
USUAL_CONTEXT = 128_000  # for models nobody knows the context of
MOST_PER_TOKEN = 8  # characters. Hardly any text has more, so a long one need not be counted to its end
PDF_BYTES = 32_000_000
PDF_PAGES, PDF_PAGES_OF_LARGE = 100, 600  # the second for models that read a million tokens

NOT_READ = "Podium could not read this file. Delete it and add it again."
GONE = "The contents of this file are missing from Podium's storage. Delete it and add it again."

_TYPE = re.compile(r"[a-z0-9.+-]+/[a-z0-9.+-]+")
_at_work: dict[uuid.UUID, asyncio.Event] = {}  # files being read right now, with the sign that it is over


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


async def get_file(session: AsyncSession, user_id: str, file_id: uuid.UUID) -> File:
    file = await session.get(File, file_id)
    if file is None or file.user_id != user_id:
        raise not_found("file")
    return file


async def get_files(session: AsyncSession, user_id: str, file_ids: list[uuid.UUID]) -> dict[uuid.UUID, File]:
    """The person's own files among these ids. Deleted ones are simply not in the answer."""
    rows = await session.scalars(select(File).where(File.id.in_(file_ids), File.user_id == user_id))
    return {file.id: file for file in rows}


async def files_in_reach(
    session: AsyncSession, user_id: str, chat: Conversation | None, *which: ColumnElement[bool]
) -> list[File]:
    """The chat's own files, then its project's, then the library's, each with the newest first.

    They come without their texts, which can be many megabytes. Get one with get_file to read it."""
    in_chat = File.conversation_id == chat.id if chat else None
    in_project = File.project_id == chat.project_id if chat and chat.project_id else None
    in_library = File.conversation_id.is_(None) & File.project_id.is_(None)
    places = [place for place in (in_chat, in_project, in_library) if place is not None]
    rows = await session.scalars(
        select(File)
        .where(File.user_id == user_id, or_(*places), *which)
        .order_by(File.created_at.desc())
        .options(defer(File.text, raiseload=True))
    )
    return sorted(rows, key=lambda file: (file.conversation_id is None, file.project_id is None))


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
    async with runtime.db.write() as session:
        if chat_id:
            await _open_chat(session, user_id, chat_id)
        if project_id:
            await _check_project(session, user_id, project_id)
    name = tidy_name(name) or "file"
    kind, mime = extract.recognise(data, name)
    place = {"conversation_id": chat_id, "project_id": project_id}
    return await _store(runtime, user_id, name, kind, mime, data, place)


async def keep(runtime: Runtime, user_id: str, chat_id: uuid.UUID, name: str, mime: str, data: bytes) -> File:
    """Store a file that a model or tool made, as part of the chat."""
    mime = mime.partition(";")[0].strip().lower()
    if not _TYPE.fullmatch(mime):  # servers send anything, and this one goes into a header later
        mime = extract.UNKNOWN
    return await _store(
        runtime, user_id, tidy_name(name) or "file", kind_of(mime), mime, data, {"conversation_id": chat_id}
    )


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
    """Delete the files that match, and their contents where no other file shares them."""
    async with runtime.db.write() as session:
        paths = set(await session.scalars(select(File.storage_path).where(which)))
        await session.execute(delete(File).where(which))
        still_used = set(await session.scalars(select(File.storage_path).where(File.storage_path.in_(paths))))
    for path in paths - still_used:
        await runtime.storage.delete(path)


def tidy_name(name: str) -> str:
    """Without folders and without signs nobody sees. The end stays, because it says what kind of file it is."""
    last = name.replace("\\", "/").rstrip("/").rpartition("/")[2]
    visible = "".join(sign for sign in " ".join(last.split()) if sign.isprintable())
    return visible.strip()[-LONGEST_NAME:]


async def _store(
    runtime: Runtime, user_id: str, name: str, kind: str, mime: str, data: bytes, place: dict[str, uuid.UUID | None]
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
    async with runtime.db.write() as session:
        session.add(file)
    if file.status == "processing":
        _start(runtime, file.id)
    return file


async def _open_chat(session: AsyncSession, user_id: str, chat_id: uuid.UUID) -> None:
    """A file can come before the first message. Several can come at the same time, so the first one wins."""
    dialect = sqlite if session.get_bind().dialect.name == "sqlite" else postgresql
    new = dialect.insert(Conversation).values(id=chat_id, user_id=user_id)
    await session.execute(new.on_conflict_do_nothing(index_elements=["id"]))
    if await session.scalar(select(Conversation.user_id).where(Conversation.id == chat_id)) != user_id:
        raise not_found("chat")


async def _check_project(session: AsyncSession, user_id: str, project_id: uuid.UUID) -> None:
    """That it is the person's own, and has room for one more file."""
    project = await session.get(Project, project_id)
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
    about, passages = await _look_into(runtime, file)
    async with runtime.db.write() as session:
        # Another process can have done the same, and the person can have deleted or renamed the file.
        file = await session.get(File, file_id, with_for_update=True)
        if file is None or file.status != "processing":
            return None
        for name, value in about.items():
            setattr(file, name, value)
        if passages:
            await session.execute(delete(Chunk).where(Chunk.file_id == file_id))  # files of an older Podium have some
            same = {"file_id": file_id, "user_id": file.user_id}
            rows = [
                {"content": piece.text, "page": piece.page, "chunk_index": index, **same}
                for index, piece in enumerate(passages)
            ]
            await session.execute(insert(Chunk), rows)
    return file.user_id if passages else None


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
        if file.kind == "pdf" and _takes_whole_pdf(file, model, among):
            return [Pdf(await runtime.storage.get(file.storage_path), file.name, file.text or "")]
    except FileNotFoundError:
        return [Text(f"[{file.name}: {GONE}]")]
    return [Text(_as_text(file, model, among))]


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
    if not model.pdfs or file.size > PDF_BYTES:
        return False
    text, context = file.text or "", model.context or USUAL_CONTEXT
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
    whole = f'<file name="{file.name}">\n{shown}\n</file>'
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
