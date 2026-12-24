"""Files people attach or keep, and what they contain."""

import asyncio
import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Integer, Select, Text, cast, func, select
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.types import Receive, Scope, Send

from app import appkey
from app.api.deps import App, Me
from app.auth import files_purpose
from app.config import settings
from app.errors import Problem, invalid, not_found, signed_out
from app.models import Conversation, File, Message, Project
from app.runtime import Runtime
from app.services import files, guests, projects
from app.services.storage import FolderStorage

router = APIRouter(tags=["files"])

PAGE = 50  # files of a list that has no end
PATIENCE = 10  # seconds an upload waits for its file to be read
FORM_BYTES = 10_000  # what the form around the file may add
BYTES_PER_TOKEN = 4  # close enough for most languages. Counting would mean loading every text for every list

# Uploads come from anywhere, and this address is the same as that of the interface. Nothing in them may run.
LOCKED = "default-src 'none'; img-src 'self'; media-src 'self'; style-src 'unsafe-inline'; sandbox"
LOCKED_PDF = "default-src 'none'; object-src 'self'; style-src 'unsafe-inline'"  # a sandbox can keep it from showing


class FileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    mime: str
    kind: Literal["image", "pdf", "audio", "text", "other"]
    size: int  # bytes
    status: Literal["processing", "ready", "error"]
    error: str | None  # what went wrong. A ready file can have a remark here: a scan has no text to search
    page_count: int | None
    tokens: int | None  # about what its text costs a model. None: no text, or not read yet
    chat_id: uuid.UUID | None  # neither this nor a project: it is in the library
    project_id: uuid.UUID | None
    created_at: datetime


class FileFound(FileOut):
    place: str | None  # the title of its chat, or the name of its project


class FilePage(BaseModel):
    files: list[FileFound]
    more: bool


class FileUse(BaseModel):
    chat_id: uuid.UUID


class FileChanges(BaseModel):
    """Only the fields that are sent are changed."""

    name: str | None = None
    project_id: uuid.UUID | None = None  # null: into the library


class FileText(BaseModel):
    text: str  # empty when the file has none
    pages: list[str] | None  # the same, page by page, for PDFs and presentations


_UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {"type": "string", "format": "binary"},
                        "chat_id": {"type": "string", "format": "uuid"},
                        "project_id": {"type": "string", "format": "uuid"},
                    },
                }
            }
        },
    }
}


@router.post("/files", openapi_extra=_UPLOAD)
async def add_file(request: Request, app: App, me: Me) -> FileOut:
    """A form with `file`, and `chat_id` or `project_id` unless it goes into the library. A chat that does not
    exist yet is made. A file that takes long to read comes back as "processing"."""
    async with _form(request, files.largest()) as form:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise invalid("Choose a file to add.", "file: missing")
        chat_id, project_id = _id_in(form, "chat_id"), _id_in(form, "project_id")
        if chat_id and project_id:
            raise invalid("A file goes into a chat or into a project, not both.")
        if (upload.size or 0) > files.largest():
            raise _too_large()
        data = await upload.read()
        name = name_of(upload)
    async with app.db.read() as session:
        await guests.check_room(session, me, len(data))
    file = await files.add(app, me.user_id, name, data, chat_id=chat_id, project_id=project_id)
    del data  # it is in the storage, and would stay in memory for as long as the reading takes
    await files.wait_until_read(app, file, PATIENCE)
    return await _one(app, me.user_id, file.id)


@router.get("/files")
async def list_files(app: App, me: Me, project_id: uuid.UUID | None = None) -> list[FileOut]:
    """Those of a project, else the library. Newest first."""
    library = File.conversation_id.is_(None) & File.project_id.is_(None)
    async with app.db.read() as session:
        if project_id:
            await projects.get_project(session, me.user_id, project_id)
        wanted = _overview(me.user_id).where(File.project_id == project_id if project_id else library)
        rows = await session.execute(wanted.order_by(File.created_at.desc()))
        return [FileOut.model_validate(row) for row in rows]


@router.get("/files/all")
async def find_files(
    app: App,
    me: Me,
    text: str = Query("", max_length=200),
    in_chats: bool = False,
    limit: int = Query(PAGE, ge=1, le=1000),
) -> FilePage:
    """Those of all chats, of all projects and of the library with this text in their names, newest first."""
    async with app.db.read() as session:
        found = await files.everywhere(session, me.user_id, text, in_chats)
        place = func.coalesce(Conversation.title, Project.name).label("place")
        rows = await session.execute(
            _overview(me.user_id)
            .add_columns(place)
            .select_from(File)
            .outerjoin(Conversation, File.conversation_id == Conversation.id)
            .outerjoin(Project, File.project_id == Project.id)
            .where(File.id.in_(found[:limit]))
        )
        by_id = {row.id: FileFound.model_validate(row) for row in rows}
    return FilePage(files=[by_id[id] for id in found[:limit] if id in by_id], more=len(found) > limit)


@router.get("/files/{file_id}")
async def get_file(file_id: uuid.UUID, app: App, me: Me) -> FileOut:
    return await _one(app, me.user_id, file_id)


@router.post("/files/{file_id}/use")
async def use_file(file_id: uuid.UUID, body: FileUse, app: App, me: Me) -> FileOut:
    """The file as a message in this chat can have it: itself when the chat can reach it, else a copy."""
    async with app.db.write() as session:
        file = await files.get_file(session, me.user_id, file_id, hold=True)
        if not await files.reaches(session, body.chat_id, file):
            await guests.check_room(session, me, file.size)
            file = await files.copy_into_chat(session, file, body.chat_id)
    await files.wait_until_read(app, file, PATIENCE)
    return await _one(app, me.user_id, file.id)


@router.patch("/files/{file_id}")
async def change_file(file_id: uuid.UUID, body: FileChanges, app: App, me: Me) -> FileOut:
    async with app.db.write() as session:
        await files.change(session, me.user_id, file_id, body.model_dump(exclude_unset=True))
    return await _one(app, me.user_id, file_id)


@router.delete("/files/{file_id}", status_code=204)
async def delete_file(file_id: uuid.UUID, app: App, me: Me, unsent: bool = False) -> None:
    """With `unsent`, only a file that was added to a message which never went out: no message of its chat has it."""
    await _one(app, me.user_id, file_id)
    which = (File.id == file_id) & (File.user_id == me.user_id)
    if unsent:
        messages = select(Message.id).where(Message.conversation_id == File.conversation_id)
        in_one = messages.where(cast(Message.parts, Text).contains(str(file_id))).exists()
        which &= File.conversation_id.is_not(None) & ~in_one
    await files.delete_with_contents(app, which)


@router.get("/files/{file_id}/text")
async def get_text(file_id: uuid.UUID, app: App, me: Me) -> FileText:
    """What Podium read in the file."""
    async with app.db.read() as session:
        file = await files.get_file(session, me.user_id, file_id)
    text = file.text or ""
    return FileText(text=text, pages=text.split("\f") if file.page_count and text else None)


@router.get("/files/{file_id}/content", response_class=FileResponse)
async def get_content(file_id: uuid.UUID, app: App, key: str = "") -> FileResponse:
    """The file itself, for pictures and downloads. Their addresses cannot carry a header, so `key` is the
    files_key of GET /me."""
    signed = appkey.verify(files_purpose(), key)
    if signed is None:
        raise signed_out()
    async with app.db.read() as session:
        columns = select(File.name, File.mime, File.kind, File.storage_path)
        file = (await session.execute(columns.where(File.id == file_id, File.user_id == signed["user"]))).first()
    if file is None:
        raise not_found("file")
    path, is_copy = await _on_disk(app, file.storage_path)
    return (_FromCopy if is_copy else FileResponse)(
        path,
        media_type=file.mime or "application/octet-stream",
        filename=file.name,
        content_disposition_type="inline" if _is_harmless(file.kind, file.mime) else "attachment",
        headers={
            "Content-Security-Policy": LOCKED_PDF if file.kind == "pdf" else LOCKED,
            "Cache-Control": "private, max-age=31536000, immutable",  # a file never changes under its id
            "ETag": f'"{file.storage_path.rpartition("/")[2]}"',
            # The hosted interface lives on another host than its API, and the key already says who may look.
            "Cross-Origin-Resource-Policy": "cross-origin" if settings.hosted else "same-origin",
        },
    )


def _is_harmless(kind: str, mime: str) -> bool:
    """What a browser may show by itself. Everything else is only downloaded."""
    return kind in ("image", "pdf", "audio") or mime.startswith("video/") or mime == "text/plain"


class _FromCopy(FileResponse):
    """Deletes what it was made from, also when the browser asked for a part that is not there or went away."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            os.unlink(self.path)


async def _on_disk(app: Runtime, stored: str) -> tuple[Path, bool]:
    """A file on this computer to answer from, piece by piece, and whether it is a copy for this answer only."""
    try:
        if isinstance(app.storage, FolderStorage):
            path = app.storage.locate(stored)
            await asyncio.to_thread(os.stat, path)
            return path, False
        data = await app.storage.get(stored)
    except FileNotFoundError as error:
        raise Problem(404, "not_found", files.GONE) from error
    return await asyncio.to_thread(_write_copy, data), True


def _write_copy(data: bytes) -> Path:
    with tempfile.NamedTemporaryFile(prefix="podium-", delete=False) as copy:
        copy.write(data)
    return Path(copy.name)


def _overview(user_id: str) -> Select:
    """Everything but the text, which can be many megabytes."""
    return select(
        *(File.id, File.name, File.mime, File.kind, File.size, File.status, File.error, File.page_count),
        *(File.conversation_id.label("chat_id"), File.project_id, File.created_at),
        (func.octet_length(File.text, type_=Integer) // BYTES_PER_TOKEN).label("tokens"),
    ).where(File.user_id == user_id)


async def _one(app: Runtime, user_id: str, file_id: uuid.UUID) -> FileOut:
    async with app.db.read() as session:
        row = (await session.execute(_overview(user_id).where(File.id == file_id))).first()
    if row is None:
        raise not_found("file")
    return FileOut.model_validate(row)


def name_of(upload: UploadFile) -> str:
    """Browsers write a quote in the name of a file as %22, because quotes stand around the name."""
    return (upload.filename or "").replace("%22", '"')


@asynccontextmanager
async def _form(request: Request, most: int) -> AsyncIterator[FormData]:
    """Reads the form in pieces, the file onto the disk, and no more than a file may have."""
    try:
        form = await MultiPartParser(request.headers, _pieces(request, most + FORM_BYTES), max_files=1).parse()
    except (MultiPartException, KeyError) as error:
        raise invalid("Podium did not understand that upload.", str(error)) from error
    try:
        yield form
    finally:
        await form.close()


async def _pieces(request: Request, most: int) -> AsyncIterator[bytes]:
    taken = 0
    async for piece in request.stream():
        taken += len(piece)
        if taken <= most:
            yield piece
    if taken > most:  # only now, because browsers show no answer before they have sent everything
        raise _too_large()


def _too_large() -> Problem:
    limit = f"{files.largest() // 1_000_000} MB"
    return Problem(413, "too_large", f"This file is larger than {limit}. Split it into smaller files and add those.")


def _id_in(form: FormData, name: str) -> uuid.UUID | None:
    value = form.get(name)
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except (AttributeError, ValueError) as error:
        raise invalid("Podium did not understand that upload.", f"{name}: not an id") from error
