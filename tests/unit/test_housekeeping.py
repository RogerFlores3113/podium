"""What is cleared away, and what is not."""

import os
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text, update

from app import housekeeping
from app.config import settings
from app.db import new_id, now
from app.models import Conversation, File, Memory, Message, SignIn, User


async def names(runtime, column) -> set[str]:
    async with runtime.db.read() as session:
        return set(await session.scalars(select(column)))


async def add(runtime, *rows) -> None:
    async with runtime.db.write() as session:
        for row in rows:
            session.add(row)
            await session.flush()


async def test_temporary_chats_go_after_a_day_and_chats_that_never_began_after_a_month_with_their_files(runtime):
    """A file can wait in the message box for a while, and the browser keeps what is typed there."""
    old, seen = now() - timedelta(hours=25), new_id()
    path = await runtime.storage.put("local", b"draft")
    empty = Conversation(id=new_id(), user_id="local", title="empty, old", updated_at=now() - timedelta(days=31))
    await add(
        runtime,
        empty,
        File(user_id="local", conversation_id=empty.id, name="draft.txt", storage_path=path),
        Conversation(user_id="local", title="empty, new", updated_at=old),
        Conversation(user_id="local", title="temporary, old", temporary=True, leaf_id=seen, updated_at=old),
        Conversation(user_id="local", title="temporary, new", temporary=True, leaf_id=seen),
        Conversation(user_id="local", title="real, old", leaf_id=seen, updated_at=old),
    )
    await housekeeping.clean_up(runtime)
    assert await names(runtime, Conversation.title) == {"empty, new", "temporary, new", "real, old"}
    assert await names(runtime, File.name) == set()
    with pytest.raises(FileNotFoundError):
        await runtime.storage.get(path)


async def test_contents_that_no_file_names_go_after_a_day(runtime):
    """They are left behind when Podium is killed while it stores a file or brings an export in."""
    named, lost, fresh = [await runtime.storage.put("local", text) for text in (b"named", b"lost", b"fresh")]
    draft = f"{lost}.1a2b3c4d"
    runtime.storage.locate(draft).write_bytes(b"lo")
    await add(runtime, File(user_id="local", name="named.txt", storage_path=named))
    yesterday = time.time() - 25 * 3600
    for path in (named, lost, draft):
        os.utime(runtime.storage.locate(path), (yesterday, yesterday))
    await housekeeping.clean_up(runtime)
    assert [await runtime.storage.holds(path) for path in (named, lost, draft, fresh)] == [True, False, False, True]


async def test_a_chat_that_is_kept_at_the_last_moment_stays(runtime, monkeypatch):
    old = now() - timedelta(hours=25)
    await add(runtime, Conversation(user_id="local", title="kept", temporary=True, leaf_id=new_id(), updated_at=old))

    async def keep_it(*_about):
        async with runtime.db.write() as session:
            await session.execute(update(Conversation).values(temporary=False))

    monkeypatch.setattr("app.services.files.delete_with_contents", keep_it)
    await housekeeping.clean_up(runtime)
    assert await names(runtime, Conversation.title) == {"kept"}


async def test_no_word_of_a_deleted_chat_stays_in_the_database_file(runtime):
    if not runtime.db.is_sqlite:
        pytest.skip("Postgres tidies up by itself")
    old = now() - timedelta(hours=25)
    chat = Conversation(id=new_id(), user_id="local", temporary=True, leaf_id=new_id(), updated_at=old)
    said = Message(conversation_id=chat.id, user_id="local", role="user", content="zebrafish")
    await add(runtime, chat, said)
    await add(runtime, Conversation(id=uuid.UUID(int=1), user_id="local", leaf_id=new_id()))
    await add(runtime, Message(conversation_id=uuid.UUID(int=1), user_id="local", role="user", content="kept"))
    await housekeeping.clean_up(runtime)
    async with runtime.db.read() as session:
        index = b"".join(await session.scalars(text("SELECT block FROM messages_fts_data")))
    assert b"kept" in index and b"zebrafish" not in index


async def test_only_sign_ins_that_ended_are_dropped(runtime):
    past, future = now() - timedelta(minutes=1), now() + timedelta(minutes=1)
    rows = [("ended", past), ("running", future), ("for ever", None)]
    await add(runtime, *(SignIn(key=key, cipher=b"x", expires_at=end) for key, end in rows))
    await housekeeping.clean_up(runtime)
    assert await names(runtime, SignIn.key) == {"running", "for ever"}


async def test_a_guest_leaves_nothing_behind_once_the_session_ended(runtime, monkeypatch):
    long_ago = now() - timedelta(hours=settings.guest_session_duration_hours, minutes=1)
    chat = Conversation(id=new_id(), user_id="guest_old", title="old")
    await add(
        runtime,
        User(clerk_id="guest_old", is_guest=True, created_at=long_ago),
        User(clerk_id="guest_new", is_guest=True),
        User(clerk_id="member", created_at=long_ago),
        chat,
        Message(conversation_id=chat.id, user_id="guest_old", role="user", content="hi"),
        Memory(user_id="guest_old", category="fact", content="old"),
        Memory(user_id="member", category="fact", content="kept"),
    )
    await housekeeping.clean_up(runtime)
    assert "guest_old" in await names(runtime, User.clerk_id), "a personal computer has no guests to clear"
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    await housekeeping.clean_up(runtime)
    assert await names(runtime, User.clerk_id) == {"local", "guest_new", "member"}
    assert await names(runtime, Memory.content) == {"kept"}
    assert await names(runtime, Message.content) == set()


async def test_it_begins_at_once(runtime):
    old = now() - timedelta(days=2)
    await add(runtime, Conversation(user_id="local", title="old", temporary=True, leaf_id=new_id(), updated_at=old))
    housekeeping.begin(runtime)
    limit = time.monotonic() + 5
    while await names(runtime, Conversation.title) and time.monotonic() < limit:
        pass
    assert await names(runtime, Conversation.title) == set()
