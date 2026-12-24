"""Files people attach, files tools make, and what a model gets to see of them."""

import uuid

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import not_found
from app.models import File
from app.providers.base import Block, Image, ModelInfo, Pdf, Text
from app.runtime import Runtime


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


async def get_file(session: AsyncSession, user_id: str, file_id: uuid.UUID) -> File:
    file = await session.get(File, file_id)
    if file is None or file.user_id != user_id:
        raise not_found("file")
    return file


async def get_files(session: AsyncSession, user_id: str, file_ids: list[uuid.UUID]) -> dict[uuid.UUID, File]:
    """The person's own files among these ids. Deleted ones are simply not in the answer."""
    rows = await session.scalars(select(File).where(File.id.in_(file_ids), File.user_id == user_id))
    return {file.id: file for file in rows}


async def keep(runtime: Runtime, user_id: str, chat_id: uuid.UUID, name: str, mime: str, data: bytes) -> File:
    """Store a file that a model or tool made, as part of the chat."""
    path = await runtime.storage.put(user_id, data)
    async with runtime.db.write() as session:
        file = File(
            user_id=user_id,
            conversation_id=chat_id,
            name=name,
            mime=mime,
            kind=kind_of(mime),
            size=len(data),
            storage_path=path,
            status="ready",
        )
        session.add(file)
    return file


async def delete_with_contents(runtime: Runtime, which: ColumnElement[bool]) -> None:
    """Delete the files that match, and their contents where no other file shares them."""
    async with runtime.db.write() as session:
        paths = set(await session.scalars(select(File.storage_path).where(which)))
        await session.execute(delete(File).where(which))
        still_used = set(await session.scalars(select(File.storage_path).where(File.storage_path.in_(paths))))
    for path in paths - still_used:
        await runtime.storage.delete(path)


async def blocks_for(runtime: Runtime, file: File, model: ModelInfo) -> list[Block]:
    """The file the way this model reads it best."""
    if file.kind == "image":
        if model.images is False:
            return [Text(f"[{file.name}: a picture, which this model cannot see]")]
        return [Text(f"[{file.name}]"), Image(await runtime.storage.get(file.storage_path), file.mime)]
    text = file.text or ""
    if file.kind == "pdf" and model.pdfs:
        return [Pdf(await runtime.storage.get(file.storage_path), file.name, text)]
    if not text:
        return [Text(f"[{file.name}: this file has no text Podium can read]")]
    return [Text(f'<file name="{file.name}">\n{text}\n</file>')]
