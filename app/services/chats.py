"""Chats, and the tree of messages in each."""

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, Uuid, bindparam, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db import new_id
from app.errors import not_found
from app.models import Chunk, Conversation, File, Message
from app.runs.parts import file_ids, settled

LOOKED_AT = 2_000  # characters at the start of a message, for a title


class ChatOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    project_id: uuid.UUID | None
    settings: dict
    leaf_id: uuid.UUID | None
    temporary: bool
    pinned_at: datetime | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


async def get_chat(session: AsyncSession, user_id: str, chat_id: uuid.UUID) -> Conversation:
    """A person's own chat. Somebody else's looks exactly like one that does not exist."""
    chat = await session.get(Conversation, chat_id)
    if chat is None:
        raise not_found("chat")
    check_owner(chat, user_id)
    return chat


def check_owner(chat: Conversation, user_id: str) -> None:
    if chat.user_id != user_id:
        raise not_found("chat")


async def messages_of(session: AsyncSession, chat_id: uuid.UUID) -> list[Message]:
    """Every message of every branch, oldest first."""
    return list(await session.scalars(select(Message).where(Message.conversation_id == chat_id).order_by(Message.seq)))


def _branch() -> Select:
    last, chat = bindparam("last", type_=Message.id.type), bindparam("chat", type_=Message.id.type)
    start = select(Message.id, Message.parent_id).where(Message.id == last, Message.conversation_id == chat)
    path = start.cte("path", recursive=True)
    parent = aliased(Message)
    path = path.union_all(select(parent.id, parent.parent_id).join(path, parent.id == path.c.parent_id))
    return select(Message).join(path, Message.id == path.c.id).order_by(Message.seq)


BRANCH = _branch()  # once, because putting it together takes longer than running it


async def branch(session: AsyncSession, chat_id: uuid.UUID, last: uuid.UUID | None) -> list[Message]:
    """The messages from the start of the chat down to `last`."""
    if last is None:
        return []
    return list(await session.scalars(BRANCH, {"last": last, "chat": chat_id}))


MARKED = re.compile(r"(\*\*|`)(?=\S)(.+?)(?<=\S)\1")  # bold text and code in Markdown


def title_from(text: str) -> str | None:
    """The first words, for a chat that has no name yet."""
    line = MARKED.sub(r"\2", " ".join(text[:LOOKED_AT].split()))
    if len(line) <= 60:
        return line or None
    return line[:60].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


async def copy_branch(session: AsyncSession, chat: Conversation, path: list[Message]) -> Conversation:
    """A new chat with copies of these messages and of the files that belong to them."""
    copy = Conversation(
        user_id=chat.user_id,
        project_id=chat.project_id,
        title=chat.title,
        named_by_user=True,
        settings={name: value for name, value in chat.settings.items() if name != "allowed_tools"},
    )
    session.add(copy)
    await session.flush()
    files = await _copy_files(session, chat.id, copy.id, path)
    ids = [new_id() for _ in path]
    rows = [
        {
            "id": id,
            "conversation_id": copy.id,
            "parent_id": parent_id,
            "user_id": message.user_id,
            "role": message.role,
            "status": "interrupted" if message.status == "running" else message.status,
            "parts": [_with_new_files(part, files) for part in settled(message.parts)],
            "content": message.content,
            "model": message.model,
            "usage": message.usage,
            "error": message.error,
            "replay": message.replay,
            "context": message.context,
            "created_at": message.created_at,
            "finished_at": message.finished_at,
        }
        for id, parent_id, message in zip(ids, [None, *ids[:-1]], path, strict=True)
    ]
    # In one go, because nobody else can write until it is done. The order of the rows is that of the chat.
    await session.execute(insert(Message), rows)
    copy.leaf_id = ids[-1]
    return copy


async def _copy_files(session: AsyncSession, old_chat: uuid.UUID, new_chat: uuid.UUID, path: list[Message]) -> dict:
    """New rows for the chat's own files. The contents are shared, so this costs no room."""
    used = {id for message in path for id in file_ids(message.parts)}
    # Held until the copies are saved, so that nobody deletes a file and its contents in between.
    rows = await session.scalars(select(File).where(File.conversation_id == old_chat).with_for_update(read=True))
    copies = {}
    for file in list(rows):
        if file.id not in used:
            continue
        values = {column.key: getattr(file, column.key) for column in File.__table__.columns}
        copy = File(**values | {"id": new_id(), "conversation_id": new_chat})
        session.add(copy)
        copies[str(file.id)] = str(copy.id)
        await session.flush()
        columns = [Chunk.user_id, Chunk.content, Chunk.chunk_index, Chunk.page, Chunk.embedding, Chunk.embedding_model]
        chunks = select(literal(copy.id, Uuid), *columns).where(Chunk.file_id == file.id).order_by(Chunk.id)
        await session.execute(insert(Chunk).from_select(["file_id", *(column.key for column in columns)], chunks))
    return copies


def _with_new_files(part: dict, copies: dict[str, str]) -> dict:
    if part.get("file_id"):
        return part | {"file_id": copies.get(str(part["file_id"]), part["file_id"])}
    if part.get("files"):
        return part | {"files": [_with_new_files(file, copies) for file in part["files"]]}
    return part
