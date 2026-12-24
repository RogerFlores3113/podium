"""The routes that take data in and give it out."""

import asyncio
import io
import json
import uuid
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote

import pytest
from sqlalchemy import select

from app import appkey
from app.api import transfer
from app.auth import GUEST, Identity
from app.config import settings
from app.db import now
from app.models import Conversation, Import, Message
from app.services import imports

FIXTURES = Path(__file__).parents[1] / "fixtures"
CHATGPT = (FIXTURES / "chatgpt/conversations-000.json").read_bytes()
CLAUDE = (FIXTURES / "claude/conversations.json").read_bytes()
FIELDS = {
    *("id", "source", "file_name", "state", "chats", "messages", "files", "memories", "skipped", "error"),
    *("instructions", "created_at", "unreadable", "projects", "prompts", "skills", "offers"),
}


async def upload(client, data: bytes, name: str = "conversations.json"):
    return await client.post("/api/imports", files={"file": (name, data)})


async def brought_in(client, data: bytes, name: str = "conversations.json") -> dict:
    """Import a file and wait for its end, as the interface does."""
    answer = await upload(client, data, name)
    assert answer.status_code == 200, answer.text
    found = answer.json()
    async with asyncio.timeout(15):
        while found["state"] == "working":
            await asyncio.sleep(0.01)
            found = (await client.get(f"/api/imports/{found['id']}")).json()
    return found


@pytest.fixture
async def key(client) -> str:
    return (await client.post("/api/export/key")).json()["key"]


async def chat_of(runtime, user_id: str = "local", title: str | None = "A fox") -> Conversation:
    """A chat with a question, an answer, and another answer that is not shown."""
    chat = Conversation(id=uuid.uuid4(), user_id=user_id, title=title)
    about = {"conversation_id": chat.id, "user_id": user_id}
    question = {"type": "text", "text": "What is this?"}
    asked = Message(id=uuid.uuid4(), role="user", parts=[question], **about)
    thought = {"type": "reasoning", "text": "It has a tail."}
    shown = [thought, {"type": "text", "text": "A fox."}]
    replies = [
        Message(id=uuid.uuid4(), role="assistant", parent_id=asked.id, parts=parts, **about)
        for parts in (shown, [{"type": "text", "text": "A dog."}])
    ]
    chat.leaf_id = replies[0].id
    async with runtime.db.write() as session:
        session.add(chat)
        await session.flush()
        session.add(asked)
        await session.flush()
        session.add_all(replies)
    return chat


# ---- importing ----


async def test_an_import_is_answered_at_once_and_followed_until_it_is_done(client, runtime):
    answer = await upload(client, CHATGPT)
    begun = answer.json()
    assert begun.keys() == FIELDS
    assert (begun["source"], begun["file_name"], begun["state"]) == ("chatgpt", "conversations.json", "working")
    assert (begun["chats"], begun["error"], begun["instructions"]) == (0, None, None)
    async with asyncio.timeout(15):
        while (found := (await client.get(f"/api/imports/{begun['id']}")).json())["state"] == "working":
            await asyncio.sleep(0.01)
    assert (found["state"], found["chats"], found["error"]) == ("done", 3, None)
    async with runtime.db.read() as session:
        assert len(list(await session.scalars(select(Conversation)))) == 3


async def test_custom_instructions_in_an_export_are_shown_and_not_applied(client):
    found = await brought_in(client, CHATGPT)
    assert found["instructions"] == "Bakes on weekends.\n\nShort answers, metric units."
    assert [offer["change"] for offer in found["offers"]] == [
        {"about": "Bakes on weekends."},
        {"instructions": "Short answers, metric units."},
    ]
    assert (await client.get("/api/me")).json()["settings"]["instructions"] == ""


async def test_a_project_called_about_is_not_taken_for_custom_instructions(client, runtime):
    change = {"instructions": "Use grams."}
    offer = {"kind": "project", "id": str(uuid.uuid4()), "name": "about", "change": change}
    counts = {"state": "done", "offers": [offer]}
    async with runtime.db.write() as session:
        session.add(Import(user_id="local", source="podium", file_name="x.zip", counts=counts))
    (found,) = (await client.get("/api/imports")).json()
    assert (found["instructions"], found["offers"]) == (None, [offer])


async def test_the_list_of_imports_has_the_newest_first(client):
    first = await brought_in(client, CLAUDE, "first.json")
    second = await brought_in(client, CLAUDE, "second.json")
    assert (first["instructions"], first["offers"]) == (None, [])
    assert [one["id"] for one in (await client.get("/api/imports")).json()] == [second["id"], first["id"]]


async def test_deleting_an_import_deletes_its_chats(client, runtime):
    found = await brought_in(client, CLAUDE)
    assert (await client.delete(f"/api/imports/{found['id']}")).status_code == 204
    assert (await client.get("/api/imports")).json() == []
    async with runtime.db.read() as session:
        assert list(await session.scalars(select(Conversation))) == []


@pytest.mark.parametrize("data", [b"", b"hello", b'{"a": 1}', b"PK\x03\x04 broken"])
async def test_a_file_that_is_no_export_is_refused_with_a_sentence(client, data):
    answer = await upload(client, data)
    assert answer.status_code == 422 and answer.json()["error"]["message"] in (imports.UNKNOWN, imports.INCOMPLETE)
    assert (await client.get("/api/imports")).json() == []


async def test_a_request_without_a_file_is_refused(client):
    refused = [
        await client.post("/api/imports", files={"other": (None, "text")}),
        await client.post("/api/imports", files={"file": (None, "text")}),
        await client.post("/api/imports", json={"file": "text"}),
        await client.post("/api/imports"),
    ]
    assert [answer.status_code for answer in refused] == [422] * 4


async def test_a_file_that_is_too_large_is_refused(client, monkeypatch):
    monkeypatch.setattr(imports, "largest", lambda: 100)
    answer = await upload(client, CHATGPT)
    assert answer.status_code == 413 and answer.json()["error"]["message"] == imports.TOO_LARGE


async def test_an_upload_that_fills_the_disk_is_told_in_a_sentence(client, monkeypatch):
    class FullDisk(io.BytesIO):
        def write(self, data):
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(transfer, "TemporaryFile", lambda dir: FullDisk())
    answer = await upload(client, CLAUDE)
    assert (answer.status_code, answer.json()["error"]["message"]) == (507, imports.FULL)


async def test_an_upload_waits_in_the_data_folder_and_leaves_nothing_there(client, runtime, monkeypatch):
    folders = []
    make = transfer.TemporaryFile

    def watched(dir):
        folders.append(dir)
        return make(dir=dir)

    monkeypatch.setattr(transfer, "TemporaryFile", watched)
    before = set(runtime.data_dir.iterdir())
    await brought_in(client, CLAUDE)
    assert folders == [runtime.data_dir] and set(runtime.data_dir.iterdir()) == before


async def test_a_second_import_waits_for_the_first(client, runtime, monkeypatch):
    go_on = asyncio.Event()
    write = imports._Writer.write

    async def held(self, batch):
        await go_on.wait()
        await write(self, batch)

    monkeypatch.setattr(imports._Writer, "write", held)
    first = (await upload(client, CLAUDE)).json()
    refused = await upload(client, CHATGPT)
    assert refused.status_code == 409 and refused.json()["error"]["message"] == imports.BUSY
    go_on.set()
    async with asyncio.timeout(15):
        while (await client.get(f"/api/imports/{first['id']}")).json()["state"] == "working":
            await asyncio.sleep(0.01)


async def test_guests_are_refused_before_they_send_a_file(runtime, visitor, monkeypatch):
    from app.api.deps import get_identity

    app = visitor._transport.app
    app.dependency_overrides[get_identity] = lambda: Identity(f"{GUEST}1", guest=True)
    monkeypatch.setattr(transfer, "_upload", None)  # reading the file would fail
    assert (await upload(visitor, CLAUDE)).status_code == 403


async def test_the_import_of_somebody_else_does_not_exist(client, runtime):
    row = Import(user_id="someone-else", source="claude", file_name="x.zip", counts={"state": "done"})
    async with runtime.db.write() as session:
        session.add(row)
    assert (await client.get("/api/imports")).json() == []
    assert (await client.get(f"/api/imports/{row.id}")).status_code == 404
    assert (await client.delete(f"/api/imports/{row.id}")).status_code == 404
    async with runtime.db.read() as session:
        assert await session.get(Import, row.id)


# ---- exporting ----


def name_in(answer) -> str:
    return unquote(answer.headers["content-disposition"].removeprefix("attachment; filename*=UTF-8''"))


async def test_a_chat_is_exported_as_markdown(client, runtime):
    chat = await chat_of(runtime, title="Füchse / foxes?")
    answer = await client.get(f"/api/chats/{chat.id}/export")
    assert answer.status_code == 200 and answer.headers["content-type"] == "text/markdown; charset=utf-8"
    assert name_in(answer) == f"{chat.created_at.astimezone():%Y-%m-%d} Füchse foxes.md"
    assert "What is this?" in answer.text and "A fox." in answer.text
    assert "A dog." not in answer.text and "It has a tail." not in answer.text


async def test_thinking_is_in_the_markdown_when_it_is_asked_for(client, runtime):
    chat = await chat_of(runtime)
    answer = await client.get(f"/api/chats/{chat.id}/export", params={"format": "markdown", "thinking": True})
    assert "It has a tail." in answer.text


async def test_a_chat_is_exported_as_json_that_can_be_imported(client, runtime):
    chat = await chat_of(runtime)
    answer = await client.get(f"/api/chats/{chat.id}/export", params={"format": "json"})
    assert answer.headers["content-type"] == "application/json" and name_in(answer).endswith("A fox.json")
    record = answer.json()
    assert (record["format"], record["id"], len(record["messages"])) == ("podium", str(chat.id), 2)
    async with runtime.db.write() as session:
        await session.execute(Conversation.__table__.delete())
    assert (await brought_in(client, answer.content))["chats"] == 1


async def test_json_keeps_the_thinking_so_that_nothing_is_lost(client, runtime):
    chat = await chat_of(runtime)
    assert "It has a tail." in (await client.get(f"/api/chats/{chat.id}/export?format=json")).text


async def test_a_chat_without_messages_can_be_exported(client, runtime):
    chat = Conversation(user_id="local")
    async with runtime.db.write() as session:
        session.add(chat)
    for wanted in ("markdown", "json"):
        assert (await client.get(f"/api/chats/{chat.id}/export", params={"format": wanted})).status_code == 200


async def test_a_format_nobody_knows_is_refused(client, runtime):
    chat = await chat_of(runtime)
    assert (await client.get(f"/api/chats/{chat.id}/export?format=pdf")).status_code == 422


async def test_everything_is_exported_as_a_zip_that_can_be_imported(client, runtime):
    await chat_of(runtime)
    await chat_of(runtime, "someone-else", "Theirs")
    answer = await client.get("/api/export")
    assert answer.headers["content-type"] == "application/zip"
    assert name_in(answer) == f"{now().astimezone():%Y-%m-%d} Podium export.zip"
    with zipfile.ZipFile(io.BytesIO(answer.content)) as package:
        assert package.testzip() is None
        names = package.namelist()
        assert json.loads(package.read("podium.json"))["format"] == "podium"
    assert len([name for name in names if name.startswith("chats/")]) == 2 and "Theirs" not in str(names)
    async with runtime.db.write() as session:
        await session.execute(Conversation.__table__.delete())
    found = await brought_in(client, answer.content, "export.zip")
    assert (found["source"], found["chats"], found["messages"]) == ("podium", 1, 3)


async def test_a_plain_link_with_a_key_downloads_without_a_header(client, runtime, key):
    chat = await chat_of(runtime)
    del client.headers["Authorization"]
    for path in (f"/api/chats/{chat.id}/export", "/api/export"):
        assert (await client.get(path, params={"key": key})).status_code == 200


async def test_a_wrong_key_opens_nothing(client, runtime):
    """Also not the key in the addresses of pictures. It lasts long, and people pass such addresses on."""
    chat = await chat_of(runtime)
    of_pictures = (await client.get("/api/me")).json()["files_key"]
    del client.headers["Authorization"]
    launch = appkey.sign("launch", {"user": "local"}, 60)
    old = appkey.sign("export", {"user": "local"}, -1)
    for path in (f"/api/chats/{chat.id}/export", "/api/export"):
        for wrong in ("", "x", "x.y", quote("é.é"), launch, old, of_pictures):
            assert (await client.get(f"{path}?key={wrong}")).status_code == 401


async def test_the_key_of_a_download_opens_nothing_else(client, key):
    del client.headers["Authorization"]
    assert (await client.get("/api/imports", params={"key": key})).status_code == 401


async def test_the_chat_of_somebody_else_cannot_be_exported(client, runtime, key):
    chat = await chat_of(runtime, "someone-else")
    path = f"/api/chats/{chat.id}/export"
    assert (await client.get(path)).status_code == 404
    del client.headers["Authorization"]
    assert (await client.get(path, params={"key": key})).status_code == 404


async def test_a_visitor_who_has_not_signed_in_gets_nothing(visitor):
    id = uuid.uuid4()
    answers = [
        await visitor.post("/api/imports", files={"file": ("x.json", CLAUDE)}),
        await visitor.get("/api/imports"),
        await visitor.get(f"/api/imports/{id}"),
        await visitor.delete(f"/api/imports/{id}"),
        await visitor.get(f"/api/chats/{id}/export"),
        await visitor.get("/api/export"),
    ]
    assert [answer.status_code for answer in answers] == [401] * 6


async def test_on_hosted_podium_a_file_may_not_be_as_large_as_at_home(monkeypatch):
    at_home = imports.largest()
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    assert 0 < imports.largest() < at_home
