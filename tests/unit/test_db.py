"""Reading and writing, on SQLite and Postgres alike."""

import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone

import aiosqlite
import pytest
from sqlalchemy import delete, func, select, text, update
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


async def test_what_a_statement_changed_is_counted_and_can_come_back(db):
    chat = await saved_chat(db)
    async with db.write() as session:
        session.add_all([message(chat, f"Message {number}") for number in range(5)])
        await session.flush()
        assert (await session.execute(update(Message).values(content="the same"))).rowcount == 5
        assert (await session.execute(delete(Message).where(Message.content == "another"))).rowcount == 0
        gone = await session.execute(delete(Message).where(Message.content == "the same").returning(Message.id))
        assert len(gone.all()) == 5


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
async def test_a_statement_makes_one_trip_to_the_thread_of_sqlite_and_the_first_one_brings_the_transaction(
    db, monkeypatch
):
    chat = await saved_chat(db)
    trips, usual = [], aiosqlite.Connection._execute

    async def counted(connection, work, *given):
        trips.append(work)
        return await usual(connection, work, *given)

    async with db.read() as session:
        await session.scalar(select(func.count()).select_from(Conversation))
    monkeypatch.setattr(aiosqlite.Connection, "_execute", counted)
    async with db.read() as session:
        for number in (1, 2):
            assert [found.id for found in await session.scalars(select(Conversation))] == [chat.id]
            assert len(trips) == number


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
async def test_nobody_else_can_write_from_the_first_statement_of_a_write_on(db, tmp_path):
    with closing(sqlite3.connect(tmp_path / "test.db", timeout=0, isolation_level=None)) as other:
        async with db.write() as session:
            await session.scalar(select(func.count()).select_from(Conversation))
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                other.execute("BEGIN IMMEDIATE")
        other.execute("BEGIN IMMEDIATE")


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
async def test_everything_a_read_sees_is_from_one_moment(db):
    count = select(func.count()).select_from(Conversation)
    async with db.read() as session:
        before = await session.scalar(count)
        await saved_chat(db)
        assert await session.scalar(count) == before
    async with db.read() as session:
        assert await session.scalar(count) == before + 1


@pytest.mark.parametrize("db", ["sqlite"], indirect=True)
async def test_a_statement_that_nobody_waits_for_any_more_leaves_the_database_free(db, tmp_path):
    long = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 1000000) SELECT max(x) FROM n"

    async def count():
        async with db.read() as session:
            await session.execute(text(long))

    counting = asyncio.create_task(count())
    await asyncio.sleep(0.05)
    counting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await counting
    chat = await saved_chat(db)
    async with db.read() as session:
        assert await session.get(Conversation, chat.id)
    with closing(sqlite3.connect(tmp_path / "test.db")) as other:
        async with asyncio.timeout(10):
            while other.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:  # somebody still reads
                await asyncio.sleep(0.05)


async def test_now_knows_its_time_zone():
    assert now().tzinfo is UTC
