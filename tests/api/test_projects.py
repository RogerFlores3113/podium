"""Projects over HTTP."""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db import new_id, now
from app.models import Conversation, File, Project
from app.services import files


@pytest.fixture
def add(client):
    async def add(name, **values) -> dict:
        answer = await client.post("/api/projects", json={"name": name} | values)
        assert answer.status_code == 200, answer.text
        return answer.json()

    return add


@pytest.fixture
def put(runtime):
    """Puts a chat or a file into a project, without the parts that belong to others."""

    async def put(row):
        async with runtime.db.write() as session:
            session.add(row)
        return row

    return put


def chat_in(project: dict | None, *, user="local", **values) -> Conversation:
    project_id = uuid.UUID(project["id"]) if project else None
    return Conversation(user_id=user, project_id=project_id, **{"leaf_id": new_id()} | values)


def file_in(project: dict | None, path="none", **values) -> File:
    about = {"name": "a.txt", "mime": "text/plain", "kind": "text", "size": 1, "status": "ready", "storage_path": path}
    return File(user_id="local", project_id=uuid.UUID(project["id"]) if project else None, **about | values)


async def projects(client) -> list[dict]:
    return (await client.get("/api/projects")).json()


async def test_every_route_needs_a_session(visitor):
    project = f"/api/projects/{uuid.uuid4()}"
    for method, path in [("GET", "/api/projects"), ("POST", "/api/projects"), ("PATCH", project), ("DELETE", project)]:
        assert (await visitor.request(method, path, json={})).status_code == 401, (method, path)


async def test_a_new_project_is_empty(client, add):
    made = await add(" Garden ", instructions="Answer like a gardener.", settings={"web": True})
    assert made["name"] == "Garden" and made["instructions"] == "Answer like a gardener."
    assert made["settings"] == {"web": True}
    assert (made["chats"], made["files"], made["pinned_at"]) == (0, 0, None)
    assert await projects(client) == [made]


async def test_a_project_counts_the_chats_it_shows_and_its_files(client, add, put):
    garden, kitchen = await add("Garden"), await add("Kitchen")
    for chat in [
        chat_in(garden),
        chat_in(garden),
        chat_in(kitchen),
        chat_in(None),
        chat_in(garden, temporary=True),
        chat_in(garden, archived_at=now()),
        chat_in(garden, leaf_id=None),  # never got a message
    ]:
        await put(chat)
    await put(file_in(garden))
    await put(file_in(None))
    found = {project["name"]: (project["chats"], project["files"]) for project in await projects(client)}
    assert found == {"Garden": (2, 1), "Kitchen": (1, 0)}


async def test_pinned_projects_come_first_and_then_the_ones_used_last(client, add, put):
    kitchen, garden, attic = [await add(name) for name in ("Kitchen", "Garden", "Attic")]
    later = now() + timedelta(minutes=5)
    await put(chat_in(kitchen, updated_at=later))
    await put(chat_in(kitchen, updated_at=now() - timedelta(days=2)))
    await client.patch(f"/api/projects/{garden['id']}", json={"pinned": True})
    listed = await projects(client)
    assert [project["name"] for project in listed] == ["Garden", "Kitchen", "Attic"]
    assert listed[1]["updated_at"][:19] == later.isoformat()[:19], "the time of its newest chat"
    assert listed[2]["updated_at"] == attic["updated_at"]


async def test_only_what_is_sent_is_changed(client, add, put):
    made = await add("Garden", instructions="Old", settings={"web": True, "effort": "low"})
    path = f"/api/projects/{made['id']}"
    await put(chat_in(made, updated_at=now() - timedelta(days=1)))
    changed = (await client.patch(path, json={"instructions": "", "settings": {"effort": "high"}})).json()
    assert (changed["name"], changed["instructions"]) == ("Garden", "")
    assert changed["settings"] == {"web": True, "effort": "high"}
    assert changed["chats"] == 1
    assert changed["updated_at"] > made["updated_at"]
    pinned = (await client.patch(path, json={"pinned": True})).json()
    assert pinned["pinned_at"] and pinned["updated_at"] == changed["updated_at"]
    assert (await client.patch(path, json={"pinned": False, "name": "Yard"})).json()["pinned_at"] is None


@pytest.mark.parametrize("name", ["", "  ", "x" * 201])
async def test_a_project_needs_a_name(client, name):
    assert (await client.post("/api/projects", json={"name": name})).status_code == 422
    assert await projects(client) == []


async def test_a_deleted_project_lets_its_chats_go_and_takes_its_files_along(client, runtime, add, put):
    garden = await add("Garden")
    chat = await put(chat_in(garden))
    own, shared = await runtime.storage.put("local", b"own"), await runtime.storage.put("local", b"shared")
    kept = await put(file_in(None, shared))
    for path in (own, shared):
        await put(file_in(garden, path))
    assert (await client.delete(f"/api/projects/{garden['id']}")).status_code == 204
    assert await projects(client) == []
    async with runtime.db.read() as session:
        assert (await session.get(Conversation, chat.id)).project_id is None
        assert [file.id for file in await session.scalars(select(File))] == [kept.id]
    assert await runtime.storage.get(shared) == b"shared"
    with pytest.raises(FileNotFoundError):
        await runtime.storage.get(own)
    assert (await client.delete(f"/api/projects/{garden['id']}")).status_code == 404


async def test_a_file_that_comes_while_its_project_is_deleted_leaves_nothing_behind(client, runtime, add, monkeypatch):
    project = await add("Garden")
    await files.add(runtime, "local", "b.txt", b"first", project_id=uuid.UUID(project["id"]))
    delete, late = files.delete_with_contents, []

    async def and_then_one_more(runtime, which):
        await delete(runtime, which)
        if not late:
            late.append(await files.add(runtime, "local", "a.txt", b"private", project_id=uuid.UUID(project["id"])))

    monkeypatch.setattr(files, "delete_with_contents", and_then_one_more)
    assert (await client.delete(f"/api/projects/{project['id']}")).status_code == 204
    assert await projects(client) == []
    assert not await runtime.storage.holds(late[0].storage_path)


async def test_half_a_character_does_not_make_the_list_unreadable(client, add):
    """JavaScript cuts an emoji in two, and sends the halves as they are."""
    made = await add("Garden", instructions="a\0b")
    assert made["instructions"] == "ab"
    is_json = {"Content-Type": "application/json"}
    changes = json.dumps({"name": "Yard\ud83d", "settings": {"note": "\ud83d", "limit": float("nan")}})
    changed = (await client.patch(f"/api/projects/{made['id']}", content=changes, headers=is_json)).json()
    assert (changed["name"], changed["settings"]) == ("Yard\ufffd", {"note": "\ufffd", "limit": None})
    assert len(await projects(client)) == 1


async def test_someone_elses_project_looks_like_none(client, runtime, put):
    theirs = await put(Project(user_id="someone-else", name="Theirs"))
    path = f"/api/projects/{theirs.id}"
    assert await projects(client) == []
    for answer in [await client.patch(path, json={"name": "Mine"}), await client.delete(path)]:
        assert answer.status_code == 404
        assert answer.json()["error"]["message"] == "This project does not exist, or it was deleted."
    async with runtime.db.read() as session:
        assert (await session.get(Project, theirs.id)).name == "Theirs"
