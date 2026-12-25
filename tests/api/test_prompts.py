"""Prompts over HTTP."""

import json
import uuid

import pytest

from app.models import Prompt


@pytest.fixture
def add(client):
    async def add(name, content="Some text") -> dict:
        answer = await client.post("/api/prompts", json={"name": name, "content": content})
        assert answer.status_code == 200, answer.text
        return answer.json()

    return add


async def names(client) -> list[str]:
    return [prompt["name"] for prompt in (await client.get("/api/prompts")).json()]


async def test_every_route_needs_a_session(visitor):
    prompt = f"/api/prompts/{uuid.uuid4()}"
    for method, path in [("GET", "/api/prompts"), ("POST", "/api/prompts"), ("PATCH", prompt), ("DELETE", prompt)]:
        assert (await visitor.request(method, path, json={})).status_code == 401, (method, path)


async def test_a_prompt_keeps_its_text_and_its_placeholders_exactly(client, add):
    text = "  Write about {{topic}} in {{ language }}.\n\n"
    made = await add("write-about", text)
    assert (made["name"], made["content"]) == ("write-about", text)
    assert (await client.get("/api/prompts")).json() == [made]


async def test_signs_that_a_database_refuses_are_left_out(client, add):
    prompt = await add("ask", "a\0b")
    assert prompt["content"] == "ab"
    is_json = {"Content-Type": "application/json"}
    changes = json.dumps({"content": "half an emoji \ud83d"})
    changed = await client.patch(f"/api/prompts/{prompt['id']}", content=changes, headers=is_json)
    assert changed.json()["content"] == "half an emoji \ufffd"


async def test_prompts_are_listed_by_name(client, add):
    for name in ("weekly-report", "2-lines", "ask"):
        await add(name)
    assert await names(client) == ["2-lines", "ask", "weekly-report"]


@pytest.mark.parametrize("name", ["", "Weekly", "weekly report", "-a", "a-", "a--b", "grüße", "a/b", "a\n", "x" * 65])
async def test_a_name_has_to_fit_behind_a_slash(client, name):
    answer = await client.post("/api/prompts", json={"name": name, "content": "x"})
    assert answer.status_code == 422
    assert "small letters" in answer.json()["error"]["message"]
    assert await names(client) == []


async def test_a_prompt_without_text_is_refused(client, add):
    answer = await client.post("/api/prompts", json={"name": "empty", "content": " \n"})
    assert (answer.status_code, answer.json()["error"]["message"]) == (422, "A prompt needs some text.")
    made = await add("full")
    assert (await client.patch(f"/api/prompts/{made['id']}", json={"content": ""})).status_code == 422


async def test_two_prompts_cannot_share_a_name(client, add):
    await add("ask")
    other = await add("tell")
    for answer in [
        await client.post("/api/prompts", json={"name": "ask", "content": "x"}),
        await client.patch(f"/api/prompts/{other['id']}", json={"name": "ask"}),
    ]:
        assert (answer.status_code, answer.json()["error"]["kind"]) == (409, "name_taken")
        assert answer.json()["error"]["message"] == "You already have a prompt named ask. Choose another name."
    assert await names(client) == ["ask", "tell"]


async def test_only_what_is_sent_is_changed(client, add):
    made = await add("ask", "old")
    path = f"/api/prompts/{made['id']}"
    changed = (await client.patch(path, json={"content": "new"})).json()
    assert (changed["name"], changed["content"]) == ("ask", "new")
    assert changed["updated_at"] > made["updated_at"] and changed["created_at"] == made["created_at"]
    assert (await client.patch(path, json={"name": "tell"})).json()["content"] == "new"
    assert (await client.patch(path, json={"name": "tell"})).status_code == 200, "its own name is not taken"


async def test_a_deleted_prompt_frees_its_name(client, add):
    path = f"/api/prompts/{(await add('ask'))['id']}"
    assert (await client.delete(path)).status_code == 204
    assert (await client.delete(path)).status_code == 404
    await add("ask")


async def test_someone_elses_prompt_looks_like_none(client, runtime, add):
    async with runtime.db.write() as session:
        theirs = Prompt(user_id="someone-else", name="ask", content="theirs")
        session.add(theirs)
    assert await names(client) == []
    path = f"/api/prompts/{theirs.id}"
    for answer in [await client.patch(path, json={"content": "mine"}), await client.delete(path)]:
        assert answer.status_code == 404
        assert answer.json()["error"]["message"] == "This prompt does not exist, or it was deleted."
    await add("ask")
