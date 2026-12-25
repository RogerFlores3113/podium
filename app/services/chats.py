"""Chats, and the tree of messages in each."""

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import ColumnElement, Select, bindparam, delete, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db import new_id
from app.errors import not_found
from app.models import Conversation, File, Message
from app.runs.parts import file_ids, settled
from app.runtime import Runtime
from app.services import files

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


async def delete_with_files(runtime: Runtime, which: ColumnElement[bool]) -> None:
    """Delete the chats that match and the files in them. A file can come at any moment, and the database would only
    drop its row and leave its contents behind."""
    their_files = File.conversation_id.in_(select(Conversation.id).where(which))
    while True:
        await files.delete_with_contents(runtime, their_files)
        async with runtime.db.write() as session:
            await session.execute(select(Conversation.id).where(which).with_for_update())  # no file comes from here on
            if await session.scalar(select(File.id).where(their_files).limit(1)) is None:
                await session.execute(delete(Conversation).where(which))
                return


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
    copies = await _copy_files(session, chat.id, copy.id, path)
    ids = [new_id() for _ in path]
    rows = [
        {
            "id": id,
            "conversation_id": copy.id,
            "parent_id": parent_id,
            "user_id": message.user_id,
            "role": message.role,
            "status": "interrupted" if message.status == "running" else message.status,
            "parts": [_with_new_files(part, copies) for part in settled(message.parts)],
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
    return {
        str(file.id): str((await files.copy(session, file, conversation_id=new_chat)).id)
        for file in list(rows)
        if file.id in used
    }


def _with_new_files(part: dict, copies: dict[str, str]) -> dict:
    if part.get("file_id"):
        return part | {"file_id": copies.get(str(part["file_id"]), part["file_id"])}
    if part.get("files"):
        return part | {"files": [_with_new_files(file, copies) for file in part["files"]]}
    return part
