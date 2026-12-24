"""Data in and out: imports, exports."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryFile
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.datastructures import Headers, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from app import appkey
from app.api.deps import App, Me, get_identity
from app.auth import GUEST, Identity
from app.db import now
from app.errors import Problem, invalid, signed_out
from app.models import Import
from app.services import exports, imports

router = APIRouter(tags=["transfer"])

FORM_BYTES = 10_000  # what the form around the file may add
KEY_SECONDS = 60


class ImportOut(BaseModel):
    id: uuid.UUID
    source: Literal["chatgpt", "claude", "podium"]
    file_name: str
    state: Literal["working", "done", "failed"]
    chats: int  # new ones, and ones that got new messages
    messages: int
    files: int
    memories: int  # that wait until the person accepts them
    skipped: int  # chats with nothing new or nothing in them, and the unreadable ones
    unreadable: int
    projects: int
    prompts: int
    skills: int
    error: str | None  # why it stopped, and what to do
    instructions: str | None  # custom instructions in the file that differ from the ones here, to read
    offers: list[imports.Offer]  # the same, and all else that would change what models are told, to apply
    created_at: datetime


# ---- in ----

_UPLOAD = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


@router.post("/imports", openapi_extra=_UPLOAD)
async def add_import(request: Request, app: App, me: Me) -> ImportOut:
    """A form with `file`: the export of ChatGPT, Claude or Podium. It is read in the background."""
    imports.check_may_begin(app, me)  # before a large file is sent for nothing
    upload = await _upload(request, app.data_dir)
    return _as_out(await imports.begin(app, me, upload.file, upload.filename or "Export"))


@router.get("/imports")
async def list_imports(app: App, me: Me) -> list[ImportOut]:
    """Newest first."""
    return [_as_out(row) for row in await imports.listed(app, me)]


@router.get("/imports/{import_id}")
async def get_import(import_id: uuid.UUID, app: App, me: Me) -> ImportOut:
    return _as_out(await imports.one(app, me, import_id))


@router.delete("/imports/{import_id}", status_code=204)
async def delete_import(import_id: uuid.UUID, app: App, me: Me) -> None:
    """Also deletes the chats that came with it."""
    await imports.remove(app, me, import_id)


def _as_out(row: Import) -> ImportOut:
    counts = imports.Counts.model_validate(row.counts).model_dump()
    offers = [imports.Offer.model_validate(offer) for offer in row.counts.get("offers", [])]
    told = [offer.change for offer in offers if offer.kind == "settings" and offer.name in ("about", "instructions")]
    return ImportOut(
        id=row.id,
        source=row.source,
        file_name=row.file_name,
        created_at=row.created_at,
        instructions="\n\n".join(text for change in told for text in change.values()) or None,
        offers=offers,
        **counts,
    )


class _FormOnDisk(MultiPartParser):
    """Keeps the file in the data folder. The place for temporary files can be small, or be memory."""

    def __init__(self, headers: Headers, stream: AsyncIterator[bytes], folder: Path):
        super().__init__(headers, stream, max_files=1)
        self._folder = folder

    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        if upload := self._current_part.file:
            upload.file = TemporaryFile(dir=self._folder)  # noqa: SIM115  (whoever reads the form closes it)


async def _upload(request: Request, folder: Path) -> UploadFile:
    try:
        form = await _FormOnDisk(request.headers, _pieces(request), folder).parse()
    except (MultiPartException, KeyError) as error:
        raise invalid("Podium did not understand that upload.", str(error)) from error
    except OSError as error:
        if imports.is_full_disk(error):
            raise Problem(507, "disk_full", imports.FULL) from error
        raise
    upload = form.get("file")
    if not isinstance(upload, UploadFile):
        await form.close()
        raise invalid("Choose a file to import.", "file: missing")
    return upload


async def _pieces(request: Request) -> AsyncIterator[bytes]:
    taken, most = 0, imports.largest() + FORM_BYTES
    async for piece in request.stream():
        taken += len(piece)
        if taken <= most:
            yield piece
    if taken > most:  # only now, because browsers show no answer before they have sent everything
        raise Problem(413, "too_large", imports.TOO_LARGE)


# ---- out ----


class ExportKey(BaseModel):
    key: str


@router.post("/export/key")
async def new_export_key(me: Me) -> ExportKey:
    """For the address of one download, which is a plain link and cannot carry a header. It opens everything a person
    has, so it is another one than the files_key of GET /me, and only lasts until the download has begun."""
    return ExportKey(key=appkey.sign("export", {"user": me.user_id}, KEY_SECONDS))


async def _reader(request: Request, key: str = "") -> Identity:
    if not key:
        return await get_identity(request)
    signed = appkey.verify("export", key)
    if signed is None:
        raise signed_out()
    return Identity(signed["user"], guest=signed["user"].startswith(GUEST))


Reader = Annotated[Identity, Depends(_reader)]


@router.get("/chats/{chat_id}/export", response_class=Response)
async def export_chat(
    chat_id: uuid.UUID, app: App, me: Reader, format: Literal["markdown", "json"] = "markdown", thinking: bool = False
) -> Response:
    """The branch being shown, as a file. `thinking` is about the Markdown. The JSON always has all of it, so that
    an import gives the same chat again."""
    chat = await exports.one_chat(app, me, chat_id)
    moment = chat.created_at or now()
    if format == "markdown":
        name = exports.file_name(chat.title, moment, ".md")
        return Response(exports.markdown(chat, thinking), media_type="text/markdown", headers=_as_download(name))
    name = exports.file_name(chat.title, moment, ".json")
    return Response(chat.model_dump_json(indent=2), media_type="application/json", headers=_as_download(name))


@router.get("/export", response_class=StreamingResponse)
async def export_everything(app: App, me: Reader) -> StreamingResponse:
    """All of a person's data as a zip: chats as JSON and as Markdown, files, projects, prompts, skills, memories
    and settings. Never keys, tokens or sign-ins."""
    name = exports.file_name("Podium export", now(), ".zip")
    return StreamingResponse(exports.everything(app, me), media_type="application/zip", headers=_as_download(name))


def _as_download(name: str) -> dict[str, str]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store"}
