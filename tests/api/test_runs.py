"""Sending over HTTP. What happens inside a run is tested in tests/unit/test_runs.py."""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import update

from app.auth import Identity
from app.models import Connection, User
from app.providers.base import Done, TextDelta
from app.services import chats, files
from tests.fakes.scripted import ScriptedAdapter


@pytest.fixture
def model(monkeypatch):
    scripted = ScriptedAdapter()
    monkeypatch.setattr("app.runs.reply.adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
async def send(runtime, client):
    """What the browser sends for a first message. Returns the request's body."""
    async with runtime.db.write() as session:
        connection = Connection(
            user_id="local", name="A", preset="custom", protocol="openai-chat", base_url="http://model"
        )
        session.add(connection)
        await session.execute(update(User).values(settings={"name_chats": "first_words"}))

    def body(text="Hi"):
        model = {"connection_id": str(connection.id), "model_id": "small"}
        return {
            "chat_id": str(uuid.uuid4()),
            "message": {"id": str(uuid.uuid4()), "parts": [{"type": "text", "text": text}]},
            "replies": [{"id": str(uuid.uuid4()), "model": model}],
        }

    return body


def frames(answer) -> list[dict]:
    return [json.loads(line.removeprefix("data: ")) for line in answer.text.split("\n\n") if line]


async def until_two_follow(runtime, run_id: str) -> None:
    """Only then does the second one, who came later, miss nothing of what happens next."""
    run = runtime.runs.get(Identity("local"), uuid.UUID(run_id))
    async with asyncio.timeout(5):
        while len(run.feed._watchers) < 2:
            await asyncio.sleep(0.001)


async def test_a_send_answers_with_the_reply_as_a_stream(client, send, model):
    model.will(TextDelta("Hello"), Done("stop"))
    body = send()
    answer = await client.post("/api/runs", json=body)
    assert answer.headers["content-type"].startswith("text/event-stream")
    assert answer.headers["cache-control"] == "no-store"
    kinds = [frame["type"] for frame in frames(answer)]
    assert (kinds[0], kinds[-1]) == ("snapshot", "end")
    chat = (await client.get(f"/api/chats/{body['chat_id']}")).json()
    assert [message["status"] for message in chat["messages"]] == ["complete", "complete"]
    assert chat["chat"]["title"] == "Hi"


async def test_a_running_reply_is_listed_followed_and_stopped(client, send, model, runtime):
    model.will(TextDelta("half"), asyncio.Event())
    body = send()
    sending = asyncio.create_task(client.post("/api/runs", json=body))
    async with asyncio.timeout(5):
        while not (runs := (await client.get("/api/runs")).json()):
            await asyncio.sleep(0.01)
    assert runs == [{"id": runs[0]["id"], "chat_id": body["chat_id"], "waiting": False}]
    assert (await client.get(f"/api/chats/{body['chat_id']}")).json()["run_id"] == runs[0]["id"]
    following = asyncio.create_task(client.get(f"/api/runs/{runs[0]['id']}/events"))
    await until_two_follow(runtime, runs[0]["id"])
    assert (await client.post(f"/api/runs/{runs[0]['id']}/stop")).status_code == 204
    sent, followed = await sending, await following
    assert frames(sent)[-2]["message"]["status"] == "stopped"
    assert frames(followed)[-2] == frames(sent)[-2]
    assert (await client.get("/api/runs")).json() == []


async def test_a_chat_that_is_read_while_its_reply_ends_has_the_whole_reply(client, send, model, runtime, monkeypatch):
    go, read = asyncio.Event(), chats.messages_of
    model.will(TextDelta("half "), go, TextDelta("whole"), Done("stop"))
    body = send()
    sending = asyncio.create_task(client.post("/api/runs", json=body))
    async with asyncio.timeout(5):
        while not (await client.get("/api/runs")).json():
            await asyncio.sleep(0.01)

    async def read_slowly(session, chat_id):
        messages = await read(session, chat_id)
        go.set()
        await sending
        return messages

    monkeypatch.setattr(chats, "messages_of", read_slowly)
    chat = (await client.get(f"/api/chats/{body['chat_id']}")).json()
    assert chat["run_id"] is None
    assert (chat["messages"][-1]["status"], chat["messages"][-1]["parts"][0]["text"]) == ("complete", "half whole")


async def test_a_new_name_is_seen_by_all_who_watch_and_who_come_later(client, send, model, runtime):
    model.will(asyncio.Event())
    body = send()
    sending = asyncio.create_task(client.post("/api/runs", json=body))
    async with asyncio.timeout(5):
        while not (runs := (await client.get("/api/runs")).json()):
            await asyncio.sleep(0.01)
    await client.patch(f"/api/chats/{body['chat_id']}", json={"title": "Mine"})
    following = asyncio.create_task(client.get(f"/api/runs/{runs[0]['id']}/events"))
    await until_two_follow(runtime, runs[0]["id"])
    await client.post(f"/api/runs/{runs[0]['id']}/stop")
    assert {"type": "title", "chat_id": body["chat_id"], "title": "Mine"} in frames(await sending)
    assert frames(await following)[0]["title"] == "Mine"


async def test_a_run_that_begins_while_its_chat_is_deleted_is_stopped(client, send, model, runtime, monkeypatch):
    model.will(Done("stop"))
    body = send()
    await client.post("/api/runs", json=body)
    model.will(asyncio.Event())
    another_try = body | {"message": None, "parent_id": body["message"]["id"], "replies": send()["replies"]}
    begun = []

    async def delete_slowly(*_about):
        begun.append(asyncio.create_task(client.post("/api/runs", json=another_try)))
        while not (await client.get("/api/runs")).json():
            await asyncio.sleep(0.01)

    monkeypatch.setattr(files, "delete_with_contents", delete_slowly)
    async with asyncio.timeout(5):
        await client.post("/api/chats/delete", json={"ids": [body["chat_id"]]})
        assert frames(await begun[0])[-1]["type"] == "end"


async def test_a_run_that_is_over_is_not_found(client):
    gone = f"/api/runs/{uuid.uuid4()}"
    assert (await client.get(f"{gone}/events")).status_code == 404
    assert (await client.post(f"{gone}/stop")).status_code == 404
    answer = {"message_id": str(uuid.uuid4()), "index": 0, "decision": "allow"}
    assert (await client.post(f"{gone}/answer", json=answer)).status_code == 404


@pytest.mark.parametrize(
    "change",
    [
        {"replies": []},
        {"message": {"id": str(uuid.uuid4()), "parts": []}},
        {"message": {"id": str(uuid.uuid4()), "parts": [{"type": "tool", "name": "x"}]}},
        {"chat_id": "not an id"},
    ],
)
async def test_a_malformed_send_is_refused_in_the_usual_shape(client, send, change):
    refused = await client.post("/api/runs", json=send() | change)
    assert refused.status_code == 422
    assert refused.json()["error"]["kind"] == "invalid"


async def test_a_model_whose_connection_is_gone_is_said_before_the_stream_begins(client, send):
    body = send()
    body["replies"][0]["model"]["connection_id"] = str(uuid.uuid4())
    refused = await client.post("/api/runs", json=body)
    assert refused.status_code == 404
    assert (await client.get(f"/api/chats/{body['chat_id']}")).status_code == 404
