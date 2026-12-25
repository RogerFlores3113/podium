"""Trying hosted Podium without an account: one model on the key of the server, and an end to everything."""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from app import config
from app.models import User
from app.providers.base import Done, TextDelta, ToolCallReady
from app.services import guests
from tests.fakes.scripted import ScriptedAdapter


@pytest.fixture(autouse=True)
def hosted(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    monkeypatch.setattr(config.settings, "guest_jwt_secret", "s" * 32)
    monkeypatch.setattr(config.settings, "openai_api_key", "key-of-the-server")
    monkeypatch.setenv("OPENAI_API_KEY", "key-of-the-server")


@pytest.fixture
def model(monkeypatch):
    scripted = ScriptedAdapter()
    monkeypatch.setattr("app.runs.reply.adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
async def guest(visitor):
    session = (await visitor.post("/api/guest/session")).json()
    visitor.headers["Authorization"] = f"Bearer {session['token']}"
    return visitor


async def ask(guest, model_id=None, replies=1, chat_id=None, file=None) -> dict:
    """Asks in a new chat, or in this one. Returns the answer of the server."""
    [connection] = (await guest.get("/api/connections")).json()
    model = {"connection_id": connection["id"], "model_id": model_id or connection["models"][0]["id"]}
    files = [{"type": "file", "file_id": file["id"]}] if file else []
    body = {
        "chat_id": chat_id or str(uuid.uuid4()),
        "message": {"id": str(uuid.uuid4()), "parts": [{"type": "text", "text": "Hi"}, *files]},
        "replies": [{"id": str(uuid.uuid4()), "model": model} for _ in range(replies)],
    }
    return await guest.post("/api/runs", json=body)


async def test_a_guest_chats_with_the_one_model_of_the_server(guest, model):
    [connection] = (await guest.get("/api/connections")).json()
    assert connection["name"] == "Podium"
    assert [offered["id"] for offered in connection["models"]] == [config.settings.chat_model]
    assert "key-of-the-server" not in str(connection)
    assert not connection["has_key"] and "OPENAI_API_KEY" not in str(connection)
    model.will(TextDelta("Hello"), Done("stop"))
    assert "Hello" in (await ask(guest)).text
    assert not (await guest.get("/api/me")).json()["abilities"]["connections"]


async def test_the_server_pays_so_it_also_chooses_the_model(guest, model):
    assert (await ask(guest, model_id="gpt-6.2-sol")).status_code == 404
    [connection] = (await guest.get("/api/connections")).json()
    path = f"/api/connections/{connection['id']}"
    for method, address in (("POST", f"{path}/refresh"), ("DELETE", path), ("PATCH", path)):
        body = {"name": "Mine"} if method == "PATCH" else None
        assert (await guest.request(method, address, json=body)).status_code == 403
    assert model.requests == []


async def test_the_key_of_the_server_neither_draws_nor_listens(guest, model):
    [connection] = (await guest.get("/api/connections")).json()
    lent = {"connection_id": connection["id"], "model_id": connection["models"][0]["id"]}
    chosen = await guest.patch("/api/settings", json={"transcription_model": lent, "image_model": lent})
    assert chosen.status_code == 200
    answer = await guest.post("/api/dictation", content=b"OggS", headers={"Content-Type": "audio/ogg"})
    assert (answer.status_code, answer.json()["error"]["kind"]) == (403, "guests_cannot")
    model.will(ToolCallReady("c1", "create_image", {"prompt": "A fox", "name": "fox"}), Done("tools"))
    model.will(TextDelta("I cannot draw."), Done("stop"))
    assert "Guests can only chat." in (await ask(guest)).text


async def test_after_the_last_reply_a_guest_has_to_sign_in(guest, model, monkeypatch):
    monkeypatch.setattr(config.settings, "guest_max_messages_per_session", 3)
    model.will(TextDelta("One"), Done("stop"))
    assert (await ask(guest)).status_code == 200
    assert (await guest.delete("/api/chats")).status_code == 204
    refused = await ask(guest, replies=3)
    assert (refused.status_code, refused.json()["error"]["kind"]) == (429, "guest_limit_reached")
    model.will(TextDelta("Two"), Done("stop"))
    model.will(TextDelta("Three"), Done("stop"))
    assert (await ask(guest, replies=2)).status_code == 200, "what was refused does not count"
    assert (await ask(guest)).status_code == 429


async def test_asking_in_many_chats_at_once_gives_no_more(guest, model, monkeypatch):
    monkeypatch.setattr(config.settings, "guest_max_messages_per_session", 2)
    for _ in range(2):
        model.will(TextDelta("Yes"), Done("stop"))
    answers = await asyncio.gather(*(ask(guest) for _ in range(5)))
    assert sorted(answer.status_code for answer in answers) == [200, 200, 429, 429, 429]


async def test_a_guest_can_keep_only_so_much(guest, monkeypatch):
    monkeypatch.setattr(guests, "FILES", 10)
    assert (await guest.post("/api/files", files={"file": ("a.txt", b"12345678")})).status_code == 200
    refused = await guest.post("/api/files", files={"file": ("b.txt", b"123")})
    assert (refused.status_code, refused.json()["error"]["kind"]) == (413, "guest_limit_reached")
    assert (await guest.post("/api/files", files={"file": ("c.txt", b"12")})).status_code == 200


async def test_copies_count_like_other_files_of_a_guest(guest, model, monkeypatch):
    chat_id = str(uuid.uuid4())
    form = {"files": {"file": ("a.txt", b"12345678")}, "data": {"chat_id": chat_id}}
    file = (await guest.post("/api/files", **form)).json()
    model.will(TextDelta("Hello"), Done("stop"))
    await ask(guest, chat_id=chat_id, file=file)
    [message, _] = (await guest.get(f"/api/chats/{chat_id}")).json()["messages"]

    async def copies() -> list[int]:
        return [
            (await guest.post(f"/api/files/{file['id']}/use", json={"chat_id": str(uuid.uuid4())})).status_code,
            (await guest.post(f"/api/chats/{chat_id}/copy", json={"message_id": message["id"]})).status_code,
        ]

    monkeypatch.setattr(guests, "FILES", 15)
    assert await copies() == [413, 413]
    assert (await guest.post(f"/api/files/{file['id']}/use", json={"chat_id": chat_id})).status_code == 200
    monkeypatch.setattr(guests, "FILES", 24)
    assert await copies() == [200, 200]


async def test_a_copied_chat_needs_room_only_for_the_files_it_takes_along(guest, model, monkeypatch):
    chat_id = str(uuid.uuid4())
    model.will(TextDelta("Hello"), Done("stop"))
    await ask(guest, chat_id=chat_id)
    [message, _] = (await guest.get(f"/api/chats/{chat_id}")).json()["messages"]
    await guest.post("/api/files", files={"file": ("later.txt", b"12345678")}, data={"chat_id": chat_id})
    monkeypatch.setattr(guests, "FILES", 10)
    assert (await guest.post(f"/api/chats/{chat_id}/copy", json={"message_id": message["id"]})).status_code == 200


async def test_files_that_come_at_the_same_time_do_not_share_the_last_room(guest, monkeypatch):
    chat_id = str(uuid.uuid4())
    form = {"files": {"file": ("a.txt", b"12345678")}, "data": {"chat_id": chat_id}}
    file = (await guest.post("/api/files", **form)).json()

    async def use(_: int) -> int:
        body = {"chat_id": str(uuid.uuid4())}
        return (await guest.post(f"/api/files/{file['id']}/use", json=body)).status_code

    async def add(number: int) -> int:
        return (await guest.post("/api/files", files={"file": ("b.txt", b"1234567%d" % number)})).status_code

    monkeypatch.setattr(guests, "FILES", 16)
    assert sorted(await asyncio.gather(*map(use, range(4)))) == [200, 413, 413, 413]
    monkeypatch.setattr(guests, "FILES", 24)
    assert sorted(await asyncio.gather(*map(add, range(4)))) == [200, 413, 413, 413]


async def test_one_place_cannot_send_guests_without_end(visitor, runtime, monkeypatch):
    monkeypatch.setattr(guests, "FROM_ONE_PLACE", 2)
    monkeypatch.setattr(guests, "TOGETHER", 3)
    runtime.door = guests.Door()

    async def ring(place) -> int:
        return (await visitor.post("/api/guest/session", headers={"CF-Connecting-IP": place})).status_code

    assert [await ring("1.1.1.1") for _ in range(3)] == [200, 200, 429]
    assert [await ring("2.2.2.2"), await ring("3.3.3.3")] == [200, 429]
    async with runtime.db.read() as session:
        assert await session.scalar(select(func.count()).where(User.is_guest)) == 3


@pytest.mark.parametrize("missing", ["openai_api_key", "guest_jwt_secret"])
async def test_without_a_key_of_the_server_there_are_no_guests(visitor, monkeypatch, missing):
    assert (await visitor.get("/api/welcome")).json()["takes_guests"]
    monkeypatch.setattr(config.settings, missing, "")
    refused = await visitor.post("/api/guest/session")
    assert (refused.status_code, refused.json()["error"]["kind"]) == (503, "no_guests")
    assert not (await visitor.get("/api/welcome")).json()["takes_guests"]
