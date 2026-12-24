"""Chats over HTTP: listing, changing, branching, deleting, searching."""

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event, insert, select, update

from app.db import new_id, now
from app.models import Chunk, Conversation, File, Message, Project
from app.services import chats, files


@pytest.fixture
def write(runtime):
    """Puts a chat with these texts into the database, question and answer in turn."""

    async def write(*texts, user="local", age_minutes=0, **chat):
        moment = now() - timedelta(minutes=age_minutes)
        async with runtime.db.write() as session:
            row = Conversation(user_id=user, title=texts[0] if texts else None, updated_at=moment, **chat)
            session.add(row)
            await session.flush()
            parent = None
            for index, text in enumerate(texts):
                message = Message(
                    id=new_id(),
                    conversation_id=row.id,
                    parent_id=parent,
                    user_id=user,
                    role="assistant" if index % 2 else "user",
                    parts=[{"type": "text", "text": text, "step": 0} if index % 2 else {"type": "text", "text": text}],
                    content=text,
                )
                session.add(message)
                await session.flush()
                parent = message.id
            row.leaf_id = parent
        return row

    return write


async def titles(client, **query):
    page = (await client.get("/api/chats", params=query)).json()
    return [chat["title"] for chat in page["pinned"]], [chat["title"] for chat in page["chats"]]


async def test_every_route_needs_a_session(visitor):
    chat = f"/api/chats/{uuid.uuid4()}"
    for method, path in [
        ("GET", "/api/chats"),
        ("GET", chat),
        ("PATCH", chat),
        ("POST", "/api/chats/delete"),
        ("DELETE", "/api/chats"),
        ("POST", "/api/chats/change"),
        ("POST", f"{chat}/copy"),
        ("GET", "/api/search?q=x"),
        ("GET", "/api/runs"),
        ("POST", "/api/runs"),
        ("GET", "/api/me"),
        ("PATCH", "/api/settings"),
    ]:
        answer = await visitor.request(method, path, json={})
        assert answer.status_code == 401, path


async def test_chats_come_newest_first_with_pinned_ones_apart(client, write):
    await write("old", age_minutes=9)
    await write("new", age_minutes=1)
    await write("kept", age_minutes=99, pinned_at=now())
    assert await titles(client) == (["kept"], ["new", "old"])


async def test_what_should_not_be_in_the_list_is_not(client, write):
    await write("mine")
    await write("theirs", user="someone-else")
    await write("temporary", temporary=True)
    await write("archived", archived_at=now())
    await write()  # got a file, but never a message
    assert await titles(client) == ([], ["mine"])
    assert await titles(client, archived=True) == ([], ["archived"])


async def test_the_list_goes_on_where_the_last_page_ended(client, write):
    for age in range(5):
        await write(f"chat {age}", age_minutes=age)
    first = (await client.get("/api/chats", params={"limit": 3})).json()
    assert first["more"]
    rest = await client.get("/api/chats", params={"limit": 3, "before": first["chats"][-1]["updated_at"]})
    assert [chat["title"] for chat in rest.json()["chats"]] == ["chat 3", "chat 4"]
    assert not rest.json()["more"]


async def test_chats_of_the_same_moment_are_not_lost_between_two_pages(client, runtime):
    moment = now()
    async with runtime.db.write() as session:
        for number in range(5):
            session.add(Conversation(user_id="local", title=str(number), leaf_id=new_id(), updated_at=moment))
        earlier = moment - timedelta(minutes=1)
        session.add(Conversation(user_id="local", title="earlier", leaf_id=new_id(), updated_at=earlier))
    first = (await client.get("/api/chats", params={"limit": 2})).json()
    rest = await client.get("/api/chats", params={"limit": 2, "before": first["chats"][-1]["updated_at"]})
    assert {chat["title"] for chat in first["chats"]} == set("01234") and first["more"]
    assert [chat["title"] for chat in rest.json()["chats"]] == ["earlier"]


async def test_a_reply_nobody_works_on_any_more_is_not_shown_as_running(client, write, runtime):
    chat = await write("question", "half an ans")
    waiting = {"type": "tool", "id": "1", "name": "send", "status": "approval", "step": 0}
    async with runtime.db.write() as session:
        reply = update(Message).where(Message.id == chat.leaf_id)
        await session.execute(reply.values(status="running", parts=[waiting]))
    [_, reply] = (await client.get(f"/api/chats/{chat.id}")).json()["messages"]
    assert (reply["status"], reply["parts"][0]["status"]) == ("interrupted", "stopped")
    copy = (await client.post(f"/api/chats/{chat.id}/copy", json={"message_id": str(chat.leaf_id)})).json()
    async with runtime.db.read() as session:
        copied = await session.scalar(select(Message).where(Message.id == uuid.UUID(copy["leaf_id"])))
    assert (copied.status, copied.parts[0]["status"]) == ("interrupted", "stopped")


async def test_a_chat_comes_with_every_message_of_every_branch(client, write, runtime):
    chat = await write("question", "answer")
    async with runtime.db.write() as session:
        question = await session.scalar(select(Message).where(Message.content == "question"))
        other = Message(
            conversation_id=chat.id, parent_id=question.id, user_id="local", role="assistant", content="other"
        )
        session.add(other)
    found = (await client.get(f"/api/chats/{chat.id}")).json()
    assert [message["parent_id"] for message in found["messages"]] == [None, str(question.id), str(question.id)]
    assert found["chat"]["leaf_id"] == str(chat.leaf_id)
    assert found["run_id"] is None


async def test_someone_elses_chat_looks_like_none(client, write):
    chat = await write("theirs", user="someone-else")
    for answer in [
        await client.get(f"/api/chats/{chat.id}"),
        await client.patch(f"/api/chats/{chat.id}", json={"title": "Mine now"}),
        await client.post(f"/api/chats/{chat.id}/copy", json={"message_id": str(chat.leaf_id)}),
    ]:
        assert answer.status_code == 404
        assert answer.json()["error"]["message"] == "This chat does not exist, or it was deleted."


async def test_only_the_sent_fields_change(client, write):
    chat = await write("question", "answer", settings={"effort": "high"})
    path = f"/api/chats/{chat.id}"
    changed = (await client.patch(path, json={"title": "Bread", "pinned": True, "settings": {"web": True}})).json()
    assert changed["title"] == "Bread" and changed["pinned_at"]
    assert changed["settings"] == {"effort": "high", "web": True}
    changed = (await client.patch(path, json={"pinned": False, "archived": True})).json()
    assert changed["title"] == "Bread" and changed["pinned_at"] is None and changed["archived_at"]


async def test_renaming_keeps_the_title_from_being_replaced(client, write, runtime):
    chat = await write("question")
    await client.patch(f"/api/chats/{chat.id}", json={"title": "Mine"})
    async with runtime.db.read() as session:
        assert (await session.get(Conversation, chat.id)).named_by_user


async def test_the_shown_branch_can_be_changed_to_a_message_of_this_chat_only(client, write):
    chat, other = await write("question", "answer"), await write("elsewhere")
    first = (await client.get(f"/api/chats/{chat.id}")).json()["messages"][0]["id"]
    changed = await client.patch(f"/api/chats/{chat.id}", json={"leaf_id": first})
    assert changed.json()["leaf_id"] == first
    assert (await client.patch(f"/api/chats/{chat.id}", json={"leaf_id": str(other.leaf_id)})).status_code == 404


async def test_a_temporary_chat_can_be_kept_but_not_the_other_way_round(client, write):
    chat = await write("question", temporary=True)
    kept = await client.patch(f"/api/chats/{chat.id}", json={"temporary": False})
    assert kept.json()["temporary"] is False
    again = await client.patch(f"/api/chats/{chat.id}", json={"temporary": True})
    assert again.json()["temporary"] is False


async def test_many_chats_move_at_once_and_only_into_ones_own_project(client, write, runtime):
    mine = [await write("a"), await write("b")]
    theirs = await write("theirs", user="someone-else")
    async with runtime.db.write() as session:
        project = Project(user_id="local", name="Bread")
        foreign = Project(user_id="someone-else", name="Theirs")
        session.add_all([project, foreign])
    ids = [str(chat.id) for chat in [*mine, theirs]]
    moved = await client.post("/api/chats/change", json={"ids": ids, "project_id": str(project.id)})
    assert moved.status_code == 204
    assert await titles(client, project_id=str(project.id)) == ([], ["b", "a"])
    async with runtime.db.read() as session:
        assert (await session.get(Conversation, theirs.id)).project_id is None
    refused = await client.post("/api/chats/change", json={"ids": ids, "project_id": str(foreign.id)})
    assert refused.status_code == 404


async def test_deleting_takes_messages_and_files_along_but_not_shared_contents(client, write, runtime):
    chat, other = await write("a", "b"), await write("c")
    shared, alone = await runtime.storage.put("local", b"shared"), await runtime.storage.put("local", b"alone")
    async with runtime.db.write() as session:
        session.add_all(
            [
                File(user_id="local", conversation_id=chat.id, name="1", storage_path=shared),
                File(user_id="local", conversation_id=other.id, name="2", storage_path=shared),
                File(user_id="local", conversation_id=chat.id, name="3", storage_path=alone),
            ]
        )
    theirs = await write("theirs", user="someone-else")
    ids = [str(chat.id), str(theirs.id), str(uuid.uuid4())]
    assert (await client.post("/api/chats/delete", json={"ids": ids})).status_code == 204
    async with runtime.db.read() as session:
        assert {row.title for row in await session.scalars(select(Conversation))} == {"c", "theirs"}
        assert {row.content for row in await session.scalars(select(Message))} == {"c", "theirs"}
        assert [row.name for row in await session.scalars(select(File))] == ["2"]
    assert await runtime.storage.get(shared) == b"shared"
    with pytest.raises(FileNotFoundError):
        await runtime.storage.get(alone)


async def test_a_file_that_comes_while_its_chat_is_deleted_leaves_nothing_behind(client, write, runtime, monkeypatch):
    chat = await write("a")
    await files.add(runtime, "local", "b.txt", b"first", chat_id=chat.id)
    delete, late = files.delete_with_contents, []

    async def and_then_one_more(runtime, which):
        await delete(runtime, which)
        if not late:
            late.append(await files.add(runtime, "local", "a.txt", b"private", chat_id=chat.id))

    monkeypatch.setattr(files, "delete_with_contents", and_then_one_more)
    assert (await client.post("/api/chats/delete", json={"ids": [str(chat.id)]})).status_code == 204
    async with runtime.db.read() as session:
        assert await session.get(Conversation, chat.id) is None
    assert not await runtime.storage.holds(late[0].storage_path)


async def test_all_chats_can_go_at_once_but_only_ones_own(client, write, runtime):
    await write("in a project", project_id=None)
    await write("archived", archived_at=now())
    await write("temporary", temporary=True)
    await write("theirs", user="someone")
    path = await runtime.storage.put("local", b"x")
    async with runtime.db.write() as session:
        chat = await session.scalar(select(Conversation).where(Conversation.title == "archived"))
        session.add(File(user_id="local", conversation_id=chat.id, name="in the chat", storage_path=path))
        session.add(File(user_id="local", name="in the library", storage_path="other"))
    assert (await client.delete("/api/chats")).status_code == 204
    async with runtime.db.read() as session:
        assert list(await session.scalars(select(Conversation.title))) == ["theirs"]
        assert list(await session.scalars(select(File.name))) == ["in the library"]
        assert set(await session.scalars(select(Message.user_id))) == {"someone"}
    with pytest.raises(FileNotFoundError):
        await runtime.storage.get(path)


async def test_a_copy_holds_the_branch_up_to_the_message_and_its_own_files(client, write, runtime):
    chat = await write("one", "two", "three")
    async with runtime.db.write() as session:
        file = File(user_id="local", conversation_id=chat.id, name="notes.txt", storage_path="x", text="flour")
        session.add(file)
        await session.flush()
        session.add(Chunk(file_id=file.id, user_id="local", content="flour", chunk_index=0))
        first, second, _ = await session.scalars(select(Message).order_by(Message.seq))
        first.parts = [{"type": "file", "file_id": str(file.id), "name": "notes.txt"}, *first.parts]
    copy = (await client.post(f"/api/chats/{chat.id}/copy", json={"message_id": str(second.id)})).json()
    assert copy["id"] != str(chat.id)
    messages = (await client.get(f"/api/chats/{copy['id']}")).json()["messages"]
    assert [message["parts"][-1]["text"] for message in messages] == ["one", "two"]
    assert messages[1]["parent_id"] == messages[0]["id"] != str(first.id)
    assert copy["leaf_id"] == messages[1]["id"]
    copied = messages[0]["parts"][0]["file_id"]
    assert copied != str(file.id)
    await client.post("/api/chats/delete", json={"ids": [str(chat.id)]})
    async with runtime.db.read() as session:
        assert (await session.get(File, uuid.UUID(copied))).text == "flour"
        assert [chunk.content for chunk in await session.scalars(select(Chunk))] == ["flour"]


async def test_a_file_that_is_deleted_while_its_chat_is_copied_stays_in_the_copy(write, runtime):
    if runtime.db.is_sqlite:
        pytest.skip("SQLite has one writer at a time")
    chat = await write("Look at this")
    path = await runtime.storage.put("local", b"x")
    file = File(user_id="local", conversation_id=chat.id, name="x.txt", storage_path=path)
    async with runtime.db.write() as session:
        session.add(file)
        await session.flush()
        part = {"type": "file", "file_id": str(file.id), "name": "x.txt"}
        await session.execute(update(Message).values(parts=[part]))
    async with runtime.db.write() as session:
        await chats.copy_branch(session, chat, await chats.branch(session, chat.id, chat.leaf_id))
        deleting = asyncio.create_task(files.delete_with_contents(runtime, File.id == file.id))
        await asyncio.wait([deleting], timeout=0.3)
    await deleting
    assert await runtime.storage.holds(path)


async def test_copying_a_long_chat_takes_few_statements_because_nobody_else_can_write_meanwhile(client, write, runtime):
    chat = await write("one")
    ids = [chat.leaf_id, *(new_id() for _ in range(3_000))]
    rows = [
        {"id": id, "parent_id": parent, "conversation_id": chat.id, "user_id": "local", "role": "user", "content": "x"}
        for parent, id in zip(ids, ids[1:], strict=False)
    ]
    async with runtime.db.write() as session:
        await session.execute(insert(Message), rows)
    sent = []
    event.listen(runtime.db.writer.sync_engine, "before_cursor_execute", lambda *about: sent.append(about[2]))
    copy = (await client.post(f"/api/chats/{chat.id}/copy", json={"message_id": str(ids[-1])})).json()
    assert len(sent) < 30
    async with runtime.db.read() as session:
        assert len(await chats.branch(session, uuid.UUID(copy["id"]), uuid.UUID(copy["leaf_id"]))) == 3_001


async def test_a_temporary_chat_is_not_copied(client, write):
    chat = await write("one", temporary=True)
    refused = await client.post(f"/api/chats/{chat.id}/copy", json={"message_id": str(chat.leaf_id)})
    assert refused.status_code == 422


async def test_search_finds_titles_and_words_also_in_the_archive(client, write):
    await write("Sourdough bread", "Feed the starter twice.")
    await write("Travel", "The starter motor is broken.", archived_at=now())
    await write("starter", user="someone-else")
    found = (await client.get("/api/search", params={"q": "starter"})).json()
    assert found["chats"] == []
    assert {(hit["title"], hit["archived"]) for hit in found["messages"]} == {
        ("Sourdough bread", False),
        ("Travel", True),
    }
    assert "\x02starter\x03" in found["messages"][0]["snippet"]
    by_title = (await client.get("/api/search", params={"q": "sourd"})).json()
    assert [chat["title"] for chat in by_title["chats"]] == ["Sourdough bread"]


@pytest.mark.parametrize("typed", ["", "   ", "%", "'\"*()", "\x00", "x\x00y"])
async def test_searching_for_nothing_finds_nothing(client, write, typed):
    await write("100 percent")
    assert (await client.get("/api/search", params={"q": typed})).json() == {"chats": [], "messages": []}
