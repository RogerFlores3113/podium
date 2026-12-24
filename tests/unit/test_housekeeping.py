"""What is cleared away, and what is not."""

import time
from datetime import timedelta

import pytest
from sqlalchemy import select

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


async def test_temporary_and_empty_chats_go_after_a_day_with_their_files(runtime):
    old, seen = now() - timedelta(hours=25), new_id()
    path = await runtime.storage.put("local", b"draft")
    empty = Conversation(id=new_id(), user_id="local", title="empty, old", updated_at=old)
    await add(
        runtime,
        empty,
        File(user_id="local", conversation_id=empty.id, name="draft.txt", storage_path=path),
        Conversation(user_id="local", title="empty, new"),
        Conversation(user_id="local", title="temporary, old", temporary=True, leaf_id=seen, updated_at=old),
        Conversation(user_id="local", title="temporary, new", temporary=True, leaf_id=seen),
        Conversation(user_id="local", title="real, old", leaf_id=seen, updated_at=old),
    )
    await housekeeping.clean_up(runtime)
    assert await names(runtime, Conversation.title) == {"empty, new", "temporary, new", "real, old"}
    assert await names(runtime, File.name) == set()
    with pytest.raises(FileNotFoundError):
        await runtime.storage.get(path)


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
    await add(runtime, Conversation(user_id="local", title="empty", updated_at=old))
    housekeeping.begin(runtime)
    limit = time.monotonic() + 5
    while await names(runtime, Conversation.title) and time.monotonic() < limit:
        pass
    assert await names(runtime, Conversation.title) == set()
