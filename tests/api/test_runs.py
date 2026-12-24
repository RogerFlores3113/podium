"""Sending over HTTP. What happens inside a run is tested in tests/unit/test_runs.py."""

import asyncio
import json
import uuid

import pytest
from sqlalchemy import update

from app.models import Connection, User
from app.providers.base import Done, TextDelta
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
    await asyncio.sleep(0.05)
    assert (await client.post(f"/api/runs/{runs[0]['id']}/stop")).status_code == 204
    sent, followed = await sending, await following
    assert frames(sent)[-2]["message"]["status"] == "stopped"
    assert frames(followed)[-2] == frames(sent)[-2]
    assert (await client.get("/api/runs")).json() == []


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
