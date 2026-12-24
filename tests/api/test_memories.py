"""Memories over HTTP."""

import uuid

from sqlalchemy import select

from app.auth import Identity
from app.db import new_id
from app.models import Conversation, Memory
from app.services import memories

ME, OTHER = Identity("local"), Identity("someone-else")


async def contents(client, **query) -> list[str]:
    return [memory["content"] for memory in (await client.get("/api/memories", params=query)).json()]


async def test_every_route_needs_a_session(visitor):
    memory = f"/api/memories/{uuid.uuid4()}"
    for method, path in [
        ("GET", "/api/memories"),
        ("POST", "/api/memories"),
        ("DELETE", "/api/memories"),
        ("PATCH", memory),
        ("DELETE", memory),
    ]:
        assert (await visitor.request(method, path, json={})).status_code == 401, (method, path)


async def test_a_memory_says_where_it_came_from(client, runtime):
    chat = Conversation(id=new_id(), user_id="local")
    async with runtime.db.write() as session:
        session.add(chat)
    await memories.save(runtime, ME, "Has a dog", "fact", chat_id=chat.id)
    await memories.save(runtime, ME, "Likes tea", "preference", origin="Cursor", waiting=True)
    tea, dog = (await client.get("/api/memories")).json()
    assert dog["chat_id"] == str(chat.id) and dog["origin"] == "" and not dog["waiting"] and not dog["edited"]
    assert tea["chat_id"] is None and tea["origin"] == "Cursor" and tea["waiting"]
    assert set(tea) == {
        "id", "category", "content", "waiting", "origin", "chat_id", "edited", "created_at", "updated_at",
    }  # fmt: skip


async def test_the_list_can_be_searched(client):
    for content in ("Has a dog", "Likes tea"):
        await client.post("/api/memories", json={"content": content})
    assert await contents(client, q="TEA") == ["Likes tea"]
    assert await contents(client, q=" ") == ["Likes tea", "Has a dog"]


async def test_writing_changing_and_deleting_one(client):
    made = (await client.post("/api/memories", json={"content": " Likes tea ", "category": "preference"})).json()
    assert (made["content"], made["category"], made["edited"]) == ("Likes tea", "preference", True)
    path = f"/api/memories/{made['id']}"
    changed = (await client.patch(path, json={"content": "Likes coffee"})).json()
    assert (changed["content"], changed["category"]) == ("Likes coffee", "preference")
    assert changed["updated_at"] > made["updated_at"]
    assert (await client.patch(path, json={"content": None})).json()["content"] == "Likes coffee"
    assert (await client.delete(path)).status_code == 204
    assert await contents(client) == []
    assert (await client.delete(path)).status_code == 404


async def test_a_waiting_memory_can_be_accepted_but_not_made_to_wait_again(client, runtime):
    memory = await memories.save(runtime, ME, "Likes tea", "preference", origin="Cursor", waiting=True)
    path = f"/api/memories/{memory.id}"
    accepted = (await client.patch(path, json={"waiting": False})).json()
    assert not accepted["waiting"] and accepted["origin"] == "Cursor" and not accepted["edited"]
    assert (await client.patch(path, json={"waiting": True})).status_code == 422


async def test_what_is_no_memory_is_explained(client):
    answer = await client.post("/api/memories", json={"content": "  "})
    assert answer.status_code == 422
    assert answer.json()["error"]["message"] == "A memory needs some text."
    assert (await client.post("/api/memories", json={"content": "x", "category": "secret"})).status_code == 422


async def test_everything_can_be_forgotten_at_once(client, runtime):
    await memories.save(runtime, ME, "Has a dog", "fact")
    await memories.save(runtime, ME, "Likes tea", "preference", waiting=True)
    await memories.save(runtime, OTHER, "Has a cat", "fact")
    assert (await client.delete("/api/memories")).status_code == 204
    async with runtime.db.read() as session:
        assert list(await session.scalars(select(Memory.content))) == ["Has a cat"]


async def test_someone_elses_memory_looks_like_none(client, runtime):
    theirs = await memories.save(runtime, OTHER, "Has a cat", "fact")
    path = f"/api/memories/{theirs.id}"
    assert await contents(client) == []
    for answer in [await client.patch(path, json={"content": "Mine now"}), await client.delete(path)]:
        assert answer.status_code == 404
        assert answer.json()["error"]["message"] == "This memory does not exist, or it was deleted."
