"""Tokens for other apps: shown once, kept as a hash, good for /mcp and nothing else."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import update

from app import config
from app.auth import identify
from app.db import now
from app.errors import Problem
from app.mcp import tokens
from app.models import ApiToken


async def make(db, name="Claude", user="local"):
    async with db.write() as session:
        return await tokens.create(session, user, name)


async def find(db, token):
    async with db.read() as session:
        return await tokens.find(session, token)


async def test_a_token_is_random_and_only_its_hash_is_kept(db):
    row, token = await make(db)
    _, other = await make(db)
    assert token.startswith("pod_") and len(token) == len("pod_") + 43  # 32 bytes
    assert token != other
    kept = [str(getattr(row, column.key)) for column in ApiToken.__table__.columns]
    assert not any(token[4:-4] in value for value in kept)
    assert row.hint == token[-4:]


async def test_a_token_leads_to_its_owner(db):
    await make(db, "Cursor", "someone-else")
    row, token = await make(db, "Claude")
    found = await find(db, token)
    assert (found.id, found.user_id, found.name) == (row.id, "local", "Claude")


async def test_a_token_that_was_deleted_or_never_made_leads_to_nobody(db):
    row, token = await make(db)
    async with db.write() as session:
        await tokens.delete(session, "local", row.id)
    for wrong in (token, "pod_made-up", "pod_", "", "ü"):
        assert await find(db, wrong) is None


async def test_the_list_has_the_persons_own_tokens_newest_first(db):
    for name in ("first", "second"):
        await make(db, name)
    await make(db, "theirs", "someone-else")
    async with db.read() as session:
        assert [row.name for row in await tokens.list_tokens(session, "local")] == ["second", "first"]
        assert await tokens.list_tokens(session, "nobody") == []


async def test_somebody_elses_token_cannot_be_deleted_and_looks_like_none(db):
    row, token = await make(db, user="someone-else")
    refusals = []
    for token_id in (row.id, uuid.uuid4()):
        with pytest.raises(Problem) as refused:
            async with db.write() as session:
                await tokens.delete(session, "local", token_id)
        refusals.append((refused.value.status, refused.value.message))
    assert refusals[0] == refusals[1] == (404, "This token does not exist, or it was deleted.")
    assert await find(db, token)


async def test_the_last_use_is_noted_at_most_once_a_minute(db):
    row, token = await make(db)
    assert row.last_used_at is None
    await tokens.note_use(db, row)
    first = (await find(db, token)).last_used_at
    assert now() - first < timedelta(seconds=30)

    await tokens.note_use(db, await find(db, token))
    assert (await find(db, token)).last_used_at == first

    async with db.write() as session:
        await session.execute(update(ApiToken).values(last_used_at=first - timedelta(seconds=61)))
    await tokens.note_use(db, await find(db, token))
    assert (await find(db, token)).last_used_at >= first


@pytest.mark.parametrize("mode", ["local", "hosted"])
async def test_a_token_does_not_open_the_rest_of_the_api(client, runtime, monkeypatch, mode):
    monkeypatch.setattr(config.settings, "podium_mode", mode)
    _, token = await make(runtime.db)
    with pytest.raises(Problem) as refused:
        await identify(token)
    assert refused.value.status == 401
    client.headers["Authorization"] = f"Bearer {token}"
    for path in ("/api/me", "/api/chats", "/api/tokens"):
        assert (await client.get(path)).status_code in (401, 404), path  # 404: no such route yet
