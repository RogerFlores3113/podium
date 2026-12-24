"""The list of chats, and what is in them."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, and_, delete, select, true, update

from app.api.deps import App, Me
from app.db import now
from app.errors import invalid, not_found
from app.models import Conversation, File, Message, Project
from app.runs.parts import MessageOut, settled, storable
from app.search import find_messages
from app.services import chats, files, guests
from app.services.chats import ChatOut

router = APIRouter(tags=["chats"])
PAGE = 60


class ChatPage(BaseModel):
    pinned: list[ChatOut]  # only on the first page
    chats: list[ChatOut]
    more: bool


class ChatWithMessages(BaseModel):
    chat: ChatOut
    messages: list[MessageOut]  # every branch, oldest first
    run_id: uuid.UUID | None  # set while a reply is being made


class ChatChanges(BaseModel):
    """Only the fields that are sent are changed."""

    title: str | None = Field(None, min_length=1, max_length=500)
    project_id: uuid.UUID | None = None
    pinned: bool | None = None
    archived: bool | None = None
    temporary: bool | None = None
    leaf_id: uuid.UUID | None = None
    settings: dict | None = None  # merged into the chat's settings


class ChatIds(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=1_000)


class ManyChanges(ChatIds):
    """Only the fields that are sent are changed."""

    project_id: uuid.UUID | None = None
    archived: bool | None = None


class Copy(BaseModel):
    message_id: uuid.UUID


class MessageFound(BaseModel):
    chat_id: uuid.UUID
    title: str | None
    message_id: uuid.UUID
    snippet: str  # each match stands between \x02 and \x03
    archived: bool
    updated_at: datetime


class Found(BaseModel):
    chats: list[ChatOut]  # by title
    messages: list[MessageFound]  # by content, best first


@router.get("/chats")
async def list_chats(
    app: App,
    me: Me,
    project_id: uuid.UUID | None = None,
    archived: bool = False,
    before: datetime | None = None,
    limit: int = Query(PAGE, ge=1, le=500),
) -> ChatPage:
    """Newest first. `before` is the updated_at of the last chat already shown."""
    wanted = select(Conversation).where(
        Conversation.user_id == me.user_id,
        Conversation.leaf_id.is_not(None),
        ~Conversation.temporary,
        Conversation.archived_at.is_not(None) if archived else Conversation.archived_at.is_(None),
    )
    if project_id:
        wanted = wanted.where(Conversation.project_id == project_id)
    unpinned = wanted.where(Conversation.pinned_at.is_(None))
    if before:
        unpinned = unpinned.where(Conversation.updated_at < before)
    async with app.db.read() as session:
        newest = unpinned.order_by(Conversation.updated_at.desc())
        rows = list(await session.scalars(newest.limit(limit + 1)))
        if more := len(rows) > limit:  # the next page starts below this moment, so all chats of it are on this one
            rows = list(await session.scalars(newest.where(Conversation.updated_at >= rows[limit - 1].updated_at)))
        pinned = wanted.where(Conversation.pinned_at.is_not(None)).order_by(Conversation.pinned_at)
        first = [] if before else list(await session.scalars(pinned))
    return ChatPage(pinned=first, chats=rows, more=more)


@router.get("/chats/{chat_id}")
async def get_chat(chat_id: uuid.UUID, app: App, me: Me) -> ChatWithMessages:
    for _ in range(2):  # a reply can end while this reads, and then the second time has all of it
        async with app.db.read() as session:
            chat = await chats.get_chat(session, me.user_id, chat_id)
            messages = await chats.messages_of(session, chat_id)
        run = next((run for run in app.runs.of_chat(me, chat_id) if run.answering), None)
        unfinished = [message for message in messages if message.status == "running"]
        if run or not unfinished:
            break
    if not run:
        for message in unfinished:  # its last save failed, so nobody will ever finish it
            message.status, message.parts = "interrupted", settled(message.parts)
    return ChatWithMessages(chat=chat, messages=messages, run_id=run.id if run else None)


@router.patch("/chats/{chat_id}")
async def change_chat(chat_id: uuid.UUID, body: ChatChanges, app: App, me: Me) -> ChatOut:
    changes = storable(body.model_dump(exclude_unset=True))
    async with app.db.write() as session:
        chat = await chats.get_chat(session, me.user_id, chat_id)
        if changes.get("title"):
            chat.title, chat.named_by_user = changes["title"], True
        if "project_id" in changes:
            await _check_project(session, me, changes["project_id"])
            chat.project_id = changes["project_id"]
        if "pinned" in changes:
            chat.pinned_at = now() if changes["pinned"] else None
        if "archived" in changes:
            chat.archived_at = now() if changes["archived"] else None
        if "temporary" in changes and not changes["temporary"]:
            chat.temporary = False  # a temporary chat can be kept, never the other way round
        if changes.get("leaf_id"):
            leaf = select(Message.id).where(Message.id == changes["leaf_id"], Message.conversation_id == chat_id)
            if await session.scalar(leaf) is None:
                raise not_found("message")
            chat.leaf_id = changes["leaf_id"]
        if changes.get("settings"):
            chat.settings = chat.settings | changes["settings"]
    if changes.get("title"):
        for run in app.runs.of_chat(me, chat_id):
            run.rename(chat.title)
    return chat


@router.post("/chats/change", status_code=204)
async def change_chats(body: ManyChanges, app: App, me: Me) -> None:
    """The same change for many chats: into a project, out of it, into the archive or back."""
    changes = body.model_dump(exclude_unset=True, exclude={"ids"})
    values = {}
    if "archived" in changes:
        values["archived_at"] = now() if changes["archived"] else None
    if "project_id" in changes:
        values["project_id"] = changes["project_id"]
    if not values:
        return
    async with app.db.write() as session:
        await _check_project(session, me, values.get("project_id"))
        mine = Conversation.user_id == me.user_id
        await session.execute(update(Conversation).where(mine, Conversation.id.in_(body.ids)).values(values))


async def _check_project(session, me: Me, project_id: uuid.UUID | None) -> None:
    if project_id:
        project = await session.get(Project, project_id)
        if project is None or project.user_id != me.user_id:
            raise not_found("project")


@router.post("/chats/delete", status_code=204)
async def delete_chats(body: ChatIds, app: App, me: Me) -> None:
    """One or many. Ids that are not there are ignored, so a repeated request is fine."""
    await _delete(app, me, Conversation.id.in_(body.ids), set(body.ids))


@router.delete("/chats", status_code=204)
async def delete_all_chats(app: App, me: Me) -> None:
    """Also those in projects and in the archive, and temporary ones."""
    await _delete(app, me, true())


async def _delete(app: App, me: Me, which: ColumnElement[bool], ids: set[uuid.UUID] | None = None) -> None:
    theirs = and_(Conversation.user_id == me.user_id, which)
    _stop_runs(app, me, ids)
    await files.delete_with_contents(app, File.conversation_id.in_(select(Conversation.id).where(theirs)))
    async with app.db.write() as session:
        await session.execute(delete(Conversation).where(theirs))
    _stop_runs(app, me, ids)  # also one that was just beginning


def _stop_runs(app: App, me: Me, chat_ids: set[uuid.UUID] | None) -> None:
    for run in app.runs.active(me):
        if chat_ids is None or run.chat.id in chat_ids:
            run.stop()


@router.post("/chats/{chat_id}/copy")
async def copy_chat(chat_id: uuid.UUID, body: Copy, app: App, me: Me) -> ChatOut:
    """A new chat with everything up to one message."""
    async with app.db.write() as session:
        chat = await chats.get_chat(session, me.user_id, chat_id)
        if chat.temporary:
            raise invalid("A temporary chat has to be kept before it can be copied.")
        path = await chats.branch(session, chat_id, body.message_id)
        if not path:
            raise not_found("message")
        sizes = await session.scalars(select(File.size).where(File.conversation_id == chat_id))
        await guests.check_room(session, me, sum(sizes))
        return await chats.copy_branch(session, chat, path)


@router.get("/search")
async def search(app: App, me: Me, q: str = Query(max_length=200)) -> Found:
    q = storable(q)
    if not q.strip():
        return Found(chats=[], messages=[])
    async with app.db.read() as session:
        by_title = await session.scalars(
            select(Conversation)
            .where(
                Conversation.user_id == me.user_id,
                Conversation.leaf_id.is_not(None),
                ~Conversation.temporary,
                Conversation.title.icontains(q.strip(), autoescape=True),
            )
            .order_by(Conversation.updated_at.desc())
            .limit(10)
        )
        hits = await find_messages(session, me.user_id, q)
        ids = {hit.conversation_id for hit in hits}
        found = {chat.id: chat for chat in await session.scalars(select(Conversation).where(Conversation.id.in_(ids)))}
        messages = [
            MessageFound(
                chat_id=hit.conversation_id,
                title=found[hit.conversation_id].title,
                message_id=hit.message_id,
                snippet=hit.snippet,
                archived=found[hit.conversation_id].archived_at is not None,
                updated_at=found[hit.conversation_id].updated_at,
            )
            for hit in hits
        ]
        return Found(chats=list(by_title), messages=messages)
