"""Somebody with an account on hosted Podium, from the token of Clerk to a reply."""

import uuid

import pytest

from app import config
from app.providers.base import Done, TextDelta
from tests.fakes.scripted import ScriptedAdapter

KEY = "sk-proj-0123456789-abcdefgh-wxyz"


@pytest.fixture
def model(monkeypatch):
    scripted = ScriptedAdapter()
    for place in ("runs.reply", "services.ask", "services.connections"):
        monkeypatch.setattr(f"app.{place}.adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
def browser(visitor, clerk, monkeypatch):
    """Sends requests the way the page does, for one account or another."""
    monkeypatch.setattr(config.settings, "podium_secret_key", "s" * 32)

    async def ask(person: str, method: str, path: str, **more):
        headers = {"Authorization": f"Bearer {clerk(sub=person)}"}
        return await visitor.request(method, f"/api{path}", headers=headers, **more)

    return ask


async def chat_with(browser, person: str) -> dict:
    """Adds a connection and asks its model something. Gives back the chat."""
    added = await browser(person, "POST", "/connections", json={"preset": "openai", "key": KEY})
    assert added.status_code == 201, added.text
    chat = str(uuid.uuid4())
    body = {
        "chat_id": chat,
        "message": {"id": str(uuid.uuid4()), "parts": [{"type": "text", "text": "Hi"}]},
        "replies": [{"id": str(uuid.uuid4()), "model": {"connection_id": added.json()["id"], "model_id": "small"}}],
    }
    assert (await browser(person, "POST", "/runs", json=body)).status_code == 200
    return (await browser(person, "GET", f"/chats/{chat}")).json()


async def test_somebody_with_an_account_chats_with_a_key_of_their_own(browser, model):
    model.will(TextDelta("Hello"), Done("stop"))
    question, answer = (await chat_with(browser, "user_one"))["messages"]
    assert (question["role"], answer["role"], answer["status"]) == ("user", "assistant", "complete")
    assert answer["parts"][0]["text"] == "Hello"
    me = (await browser("user_one", "GET", "/me")).json()
    assert me["abilities"]["connections"], "an account is no guest"


async def test_an_account_sees_nothing_of_another_one(browser, model):
    chat = (await chat_with(browser, "user_one"))["chat"]
    assert (await browser("user_two", "GET", f"/chats/{chat['id']}")).status_code == 404
    assert (await browser("user_two", "GET", "/chats")).json()["chats"] == []
    assert (await browser("user_two", "GET", "/connections")).json() == []
    [connection] = (await browser("user_one", "GET", "/connections")).json()
    assert connection["has_key"] and KEY not in str(connection)
