"""Settings survive changes of Podium and of each other."""

import asyncio

import pytest
from sqlalchemy import update

from app.models import User
from app.services import user_settings


async def store(runtime, values) -> None:
    async with runtime.db.write() as session:
        await session.execute(update(User).values(settings=values))


async def load(runtime, user="local"):
    async with runtime.db.read() as session:
        return await user_settings.load(session, user)


async def test_someone_new_gets_the_defaults(runtime):
    assert await load(runtime) == user_settings.UserSettings()
    assert await load(runtime, "nobody") == user_settings.UserSettings()


async def test_what_this_version_cannot_read_falls_back_alone(runtime):
    await store(runtime, {"about": "A baker", "memory": "sometimes", "from_the_future": 1})
    settings = await load(runtime)
    assert (settings.about, settings.memory) == ("A baker", True)


async def test_a_change_keeps_the_rest_and_null_removes_from_ui(runtime):
    await store(runtime, {"about": "A baker", "ui": {"theme": "ocean", "size": 2}})
    async with runtime.db.write() as session:
        changed = await user_settings.change(session, "local", {"memory": False, "ui": {"theme": None, "wide": True}})
    assert changed == await load(runtime)
    assert (changed.about, changed.memory, changed.ui) == ("A baker", False, {"size": 2, "wide": True})


async def test_a_change_that_makes_no_sense_changes_nothing(runtime):
    await store(runtime, {"about": "A baker"})
    with pytest.raises(ValueError):
        async with runtime.db.write() as session:
            await user_settings.change(session, "local", {"about": "x", "name_chats": "never"})
    assert (await load(runtime)).about == "A baker"


async def test_a_rule_this_version_does_not_know_takes_no_other_rule_with_it(runtime):
    await store(runtime, {"tool_rules": {"python": "off", "web_search": "on Sundays"}})
    assert (await load(runtime)).tool_rules == {"python": "off"}


async def test_two_windows_that_change_something_at_the_same_moment_both_count(runtime):
    async def change(changes):
        async with runtime.db.write() as session:
            await user_settings.change(session, "local", changes)

    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"about": "A baker"})
        second = asyncio.create_task(change({"memory": False}))
        await asyncio.sleep(0.1)  # long enough to read what is about to change
    await second
    settings = await load(runtime)
    assert (settings.about, settings.memory) == ("A baker", False)
