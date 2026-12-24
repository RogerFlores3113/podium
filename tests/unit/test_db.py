"""Reading and writing, on SQLite and Postgres alike."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.db import new_id, now
from app.models import Conversation, Message


def message(chat: Conversation, text: str, parent: Message | None = None, **values) -> Message:
    return Message(
        conversation_id=chat.id,
        user_id=chat.user_id,
        parent_id=parent.id if parent else None,
        role="user",
        content=text,
        **values,
    )


async def saved_chat(db, **values) -> Conversation:
    async with db.write() as session:
        chat = Conversation(user_id="local", **values)
        session.add(chat)
    return chat


async def test_a_write_that_fails_leaves_nothing_behind(db):
    with pytest.raises(RuntimeError):
        async with db.write() as session:
            session.add(Conversation(user_id="local"))
            await session.flush()
            raise RuntimeError("stop")
    async with db.read() as session:
        assert await session.scalar(select(func.count()).select_from(Conversation)) == 0


async def test_many_writes_at_once_all_succeed(db):
    async def write(number):
        async with db.write() as session:
            session.add(Conversation(user_id="local", title=str(number)))

    await asyncio.gather(*(write(number) for number in range(40)))
    async with db.read() as session:
        assert await session.scalar(select(func.count()).select_from(Conversation)) == 40


async def test_times_come_back_in_utc_whatever_zone_they_were_given_in(db):
    moment = datetime(2026, 12, 24, 20, 30, tzinfo=timezone(timedelta(hours=-6)))
    chat = await saved_chat(db, created_at=moment)
    async with db.read() as session:
        loaded = await session.get(Conversation, chat.id)
    assert loaded.created_at == moment
    assert loaded.created_at.tzinfo is UTC


async def test_an_empty_json_value_is_stored_as_no_value(db):
    chat = await saved_chat(db)
    async with db.write() as session:
        session.add(message(chat, "hi", usage=None))
    async with db.read() as session:
        assert await session.scalar(select(func.count()).where(Message.usage.is_(None))) == 1


async def test_deleting_a_very_long_chat_deletes_every_message(db):
    chat = await saved_chat(db)
    async with db.write() as session:
        parent = None
        for number in range(1500):
            parent = message(chat, f"message {number}", parent, id=None)
            session.add(parent)
            await session.flush()
    async with db.write() as session:
        await session.delete(await session.get(Conversation, chat.id))
    async with db.read() as session:
        assert await session.scalar(select(func.count()).select_from(Message)) == 0


async def test_a_failure_does_not_repeat_what_a_message_said(db):
    """Failures go to the log file, also those about temporary chats."""
    with pytest.raises(IntegrityError) as failure:
        async with db.write() as session:
            session.add(message(Conversation(id=new_id(), user_id="local"), "my secret diary"))
    assert "diary" not in str(failure.value)


async def test_now_knows_its_time_zone():
    assert now().tzinfo is UTC
