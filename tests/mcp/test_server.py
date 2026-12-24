"""Podium as an MCP server: who gets in, what they are offered, and what each tool gives them."""

import asyncio
import subprocess
import sys
import time
import types
import uuid
from datetime import timedelta

import pytest
from mcp import MCPError
from sqlalchemy import update

from app import config, services
from app.auth import GUEST, Identity, ensure_user, new_session
from app.db import now
from app.mcp import server, tokens
from app.mcp.server import Caller
from app.models import Connection, Conversation, File, Memory, Message, Prompt
from app.pace import Pace
from app.providers.base import Done, ProviderError, TextDelta, Usage
from app.runtime import Runtime
from app.services import ask, memories, usage, user_settings
from app.tools.base import ToolFailed
from tests.fakes.scripted import ScriptedAdapter
from tests.mcp.server_helpers import connect, let_in, served, switch, write_chat

FREE = ["search_chats", "read_chat", "search_files", "search_memories", "save_memory", "list_models"]


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")


@pytest.fixture
def caller(runtime):
    return Caller(runtime, Identity("local"), "Claude")


@pytest.fixture
def model(monkeypatch):
    scripted = ScriptedAdapter()
    monkeypatch.setattr(ask, "adapter_for", lambda _protocol: scripted)
    return scripted


async def add(runtime, *rows):
    async with runtime.db.write() as session:
        session.add_all(rows)
    return rows[0]


def a_connection(name="Home", models=("small", "big"), user="local", **values):
    known = [model if isinstance(model, dict) else {"id": model, "name": model.title()} for model in models]
    address = {"preset": "custom", "protocol": "openai-chat", "base_url": "http://model"}
    return Connection(user_id=user, name=name, models=known, **address | values)


# ---- who gets in ----

LIST_TOOLS = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/list",
    "params": {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "curl", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    },
}
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2026-07-28",
    "Mcp-Method": "tools/list",
}


async def knock(browser, authorization=None, **headers):
    """One request for the list of tools, the way it goes over the wire."""
    given = {"Authorization": authorization} if authorization else {}
    return await browser.post("/mcp", json=LIST_TOOLS, headers=HEADERS | given | headers)


async def test_while_sharing_is_off_nothing_is_at_the_address(visitor, runtime):
    token = await let_in(runtime, on=False)
    for authorization in (None, "Bearer pod_wrong", f"Bearer {token}"):
        refused = await knock(visitor, authorization)
        assert refused.status_code == 404
        assert "settings" in refused.json()["error"]["message"]
    assert (await visitor.get("/mcp")).status_code == 404


async def test_only_a_token_opens_the_address(visitor, runtime):
    token = await let_in(runtime)
    assert (await knock(visitor, f"Bearer {token}")).status_code == 200
    missing = await knock(visitor)
    assert (missing.status_code, missing.headers["WWW-Authenticate"]) == (401, 'Bearer realm="podium"')
    for wrong in ("Bearer pod_wrong", f"Basic {token}", token, f"Bearer {new_session()}"):
        refused = await knock(visitor, wrong)
        assert refused.status_code == 401
        assert refused.headers["WWW-Authenticate"] == 'Bearer realm="podium", error="invalid_token"'
        assert "token" in refused.json()["error"]["message"]


async def test_a_deleted_token_opens_nothing(visitor, runtime):
    token = await let_in(runtime)
    async with runtime.db.write() as session:
        await tokens.delete(session, "local", (await tokens.find(session, token)).id)
    assert (await knock(visitor, f"Bearer {token}")).status_code == 401


async def test_another_name_and_another_website_are_refused_before_the_token_counts(visitor, runtime):
    good = f"Bearer {await let_in(runtime)}"
    assert (await knock(visitor, good, Host="podium.evil.example")).status_code == 421
    assert (await knock(visitor, good, Origin="https://evil.example")).status_code == 403
    assert (await knock(visitor, good, Origin="http://127.0.0.1:7635")).status_code == 200


async def test_the_interface_is_served_next_to_the_address(visitor, runtime):
    good = {"Authorization": f"Bearer {await let_in(runtime)}"}
    assert "text/html" in (await visitor.get("/")).headers["Content-Type"]
    assert (await visitor.get("/mcp", headers=good)).status_code == 405  # there is nothing to listen to


async def test_the_last_use_of_a_token_is_noted(visitor, runtime):
    token = await let_in(runtime)
    await knock(visitor, f"Bearer {token}")
    async with asyncio.timeout(5):
        while True:
            async with runtime.db.read() as session:
                if (await tokens.find(session, token)).last_used_at:
                    return
            await asyncio.sleep(0.01)


async def test_apps_that_arrive_together_share_one_server(visitor, runtime, monkeypatch):
    built, build = [], server.build_server
    monkeypatch.setattr(server, "build_server", lambda: built.append(build()) or built[-1])
    good = f"Bearer {await let_in(runtime)}"
    answers = await asyncio.gather(*(knock(visitor, good) for _ in range(5)))
    assert [answer.status_code for answer in answers] == [200] * 5
    assert len(built) == 1


async def test_after_a_crash_in_the_library_the_address_opens_again(visitor, runtime, monkeypatch, caplog):
    made, make = [], server._session_manager
    monkeypatch.setattr(server, "_session_manager", lambda: made.append(make()) or made[-1])
    good = f"Bearer {await let_in(runtime)}"
    assert (await knock(visitor, good)).status_code == 200

    async def crash():
        raise RuntimeError("a fault in the library")

    made[0]._task_group.start_soon(crash)
    async with asyncio.timeout(5):
        while "a fault in the library" not in caplog.text:
            await asyncio.sleep(0.001)
    assert (await knock(visitor, good)).status_code == 200
    assert len(made) == 2


async def test_on_hosted_podium_each_token_opens_its_owners_chats_only(runtime, hosted):
    people = ["user_ann", "user_ben"]
    given = {}
    for person in people:
        await ensure_user(runtime.db, Identity(person))
        given[person] = await let_in(runtime, user=person)
        await write_chat(runtime, f"bread for {person}", user=person)

    async def search(address, person):
        async with connect(address, given[person]) as app:
            found = [await app.call_tool("search_chats", {"query": "bread"}) for _ in range(5)]
            return {chat["snippet"] for result in found for chat in result.structured_content["chats"]}

    async with served(runtime) as address:
        assert await asyncio.gather(*(search(address, person) for person in people)) == [
            {"bread for user_ann"},
            {"bread for user_ben"},
        ]


async def test_on_hosted_podium_the_switch_is_each_persons_own_and_guests_stay_out(visitor, runtime, hosted):
    for person in ("user_ann", "user_ben", f"{GUEST}1"):
        await ensure_user(runtime.db, Identity(person))
    shares = await let_in(runtime, user="user_ann")
    keeps = await let_in(runtime, user="user_ben", on=False)
    guest = await let_in(runtime, user=f"{GUEST}1")
    assert (await knock(visitor, f"Bearer {shares}")).status_code == 200
    assert (await knock(visitor, f"Bearer {keeps}")).status_code == 404
    assert (await knock(visitor, f"Bearer {guest}")).status_code == 401
    assert (await knock(visitor)).status_code == 401


# ---- what they are offered ----


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_another_app_finds_a_chat_and_reads_it(runtime, mode):
    chat = await write_chat(runtime, "My sourdough smells of acetone", "It is hungry. Feed it.", title="Starter")
    token = await let_in(runtime)
    async with served(runtime) as address, connect(address, token, mode) as app:
        assert app.server_info.title == "Podium"
        assert (app.protocol_version == "2026-07-28") == (mode == "auto")
        assert [tool.name for tool in (await app.list_tools()).tools] == FREE
        [found] = (await app.call_tool("search_chats", {"query": "hungry"})).structured_content["chats"]
        assert (found["chat_id"], found["title"], found["message"]) == (str(chat.id), "Starter", 2)
        read = await app.call_tool("read_chat", {"chat_id": found["chat_id"], "start": found["message"]})
        assert read.structured_content["messages"] == [
            {"number": 2, "role": "assistant", "text": "It is hungry. Feed it."}
        ]


async def test_a_switch_counts_from_the_next_call_on(runtime):
    token = await let_in(runtime, tools=["read_chat"])
    async with served(runtime) as address, connect(address, token) as app:
        assert [tool.name for tool in (await app.list_tools()).tools] == ["read_chat"]
        refused = await app.call_tool("search_chats", {"query": "bread"})
        assert refused.is_error
        assert refused.content[0].text == "The user has switched search_chats off in Podium."

        await switch(runtime, tools=["search_chats"])
        assert [tool.name for tool in (await app.list_tools(cache_mode="refresh")).tools] == ["search_chats"]
        assert not (await app.call_tool("search_chats", {"query": "bread"})).is_error


async def test_every_tool_explains_itself_and_says_what_it_can_change(runtime):
    token = await let_in(runtime, tools=[offer.name for offer in server.OFFERS])
    async with served(runtime) as address, connect(address, token) as app:
        tools = {tool.name: tool for tool in (await app.list_tools()).tools}
    assert list(tools) == [*FREE, "ask_model"]
    for tool in tools.values():
        assert tool.title and len(tool.description) > 40 and "  " not in tool.description
        assert "caller" not in tool.input_schema["properties"]
    changing = {name for name, tool in tools.items() if not tool.annotations.read_only_hint}
    assert changing == {"save_memory", "ask_model"}
    assert [name for name, tool in tools.items() if tool.annotations.open_world_hint] == ["ask_model"]
    assert not any(tool.annotations.destructive_hint for tool in tools.values())


async def test_an_app_learns_what_to_do_differently_but_nothing_about_a_crash(runtime, monkeypatch):
    async def crash(*_):
        raise RuntimeError("/home/me/podium.db is broken")

    monkeypatch.setattr(server, "find_messages", crash)
    token = await let_in(runtime)
    async with served(runtime) as address, connect(address, token) as app:
        lost = await app.call_tool("read_chat", {"chat_id": str(uuid.uuid4())})
        assert lost.is_error and lost.content[0].text == "There is no such chat. Use search_chats to find one."
        wrong = await app.call_tool("read_chat", {"chat_id": "zzz"})
        assert wrong.is_error and "chat_id" in wrong.content[0].text
        broken = await app.call_tool("search_chats", {"query": "bread"})
        assert broken.is_error and broken.content[0].text == "Error executing tool search_chats"


async def test_saved_prompts_can_be_used_in_another_app(runtime):
    await add(
        runtime,
        Prompt(user_id="local", name="review", content="Review this text.\n\nBe strict."),
        Prompt(user_id="someone-else", name="theirs", content="x"),
    )
    token = await let_in(runtime)
    async with served(runtime) as address, connect(address, token) as app:
        [prompt] = (await app.list_prompts()).prompts
        assert (prompt.name, prompt.description) == ("review", "Review this text. Be strict.")
        [message] = (await app.get_prompt("review")).messages
        assert (message.role, message.content.text) == ("user", "Review this text.\n\nBe strict.")
        with pytest.raises(MCPError, match="theirs"):
            await app.get_prompt("theirs")

        await switch(runtime, tools=FREE)
        assert (await app.list_prompts(cache_mode="refresh")).prompts == []
        with pytest.raises(MCPError):
            await app.get_prompt("review")


async def test_another_app_asks_for_what_a_prompt_leaves_open(runtime):
    text = "Write about {{topic}} in {{ language }}, and only about {{topic}}. Keep {this} and {{}}."
    await add(runtime, Prompt(user_id="local", name="post", content=text))
    token = await let_in(runtime)
    async with served(runtime) as address, connect(address, token) as app:
        [prompt] = (await app.list_prompts()).prompts
        assert [(blank.name, blank.required) for blank in prompt.arguments] == [("topic", True), ("language", True)]
        [message] = (await app.get_prompt("post", {"topic": "\\1 {{language}}", "language": "Dutch"})).messages
        assert message.content.text == (
            "Write about \\1 {{language}} in Dutch, and only about \\1 {{language}}. Keep {this} and {{}}."
        )
        [message] = (await app.get_prompt("post", {"topic": "rye"})).messages
        assert message.content.text.startswith("Write about rye in {{ language }}, and")


async def test_a_prompt_with_a_long_row_of_spaces_holds_nobody_up(runtime):
    await add(runtime, Prompt(user_id="local", name="wide", content="{{a" + " " * 100_000 + "b"))
    token = await let_in(runtime)
    async with served(runtime) as address, connect(address, token) as app:
        started = time.monotonic()
        [prompt] = (await app.list_prompts()).prompts
    assert prompt.arguments == []
    assert time.monotonic() - started < 10


async def test_what_is_shared_before_anybody_decides_costs_nothing(runtime):
    async with runtime.db.read() as session:
        share = (await user_settings.load(session, "local")).share
    assert not share.on
    assert server.switched_on(share.tools) == [*FREE, "saved_prompts"]
    assert server.switched_on(["ask_model", "read_chat", "from-a-newer-podium"]) == ["read_chat", "ask_model"]


async def test_podium_ends_at_once_while_an_app_waits_for_a_model(db, model, monkeypatch):
    monkeypatch.setattr(config.settings, "podium_database_url", db.url)
    model.will(asyncio.Event())
    runtime = Runtime(port=7635)
    async with runtime.running():
        await add(runtime, a_connection())
        token = await let_in(runtime, tools=["ask_model"])
        async with served(runtime) as address, connect(address, token) as app:
            question = asyncio.create_task(app.call_tool("ask_model", {"question": "Hm?", "model": "small"}))
            while not model.requests:
                await asyncio.sleep(0.01)
            started = time.monotonic()
            await runtime.jobs.close()
            question.cancel()
    assert time.monotonic() - started < 10


def test_starting_podium_does_not_load_the_mcp_library():
    code = "import sys, app.main, app.api.share, app.mcp.server; sys.exit('mcp' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], timeout=30).returncode == 0


def test_the_library_can_be_loaded_while_podium_loads_it_for_a_tool_server():
    code = """
import threading, time
from app.mcp.server import build_server

def for_a_tool_server():
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

other = threading.Thread(target=for_a_tool_server)
other.start()
time.sleep(0.1)
build_server()
other.join()
"""
    done = subprocess.run([sys.executable, "-c", code], timeout=30, capture_output=True, text=True)
    assert (done.returncode, done.stderr) == (0, "")


# ---- what the tools give them ----


async def test_chats_are_found_by_their_words_and_by_their_title(caller, runtime):
    by_words = await write_chat(runtime, "Three days in Lisbon?", "Skip the tram.", "And Porto?", title="Trip")
    by_title = await write_chat(runtime, "hello", title="Lisbon hotels")
    found = {chat.chat_id: chat for chat in (await server.search_chats(caller, "lisbon")).chats}
    assert set(found) == {by_words.id, by_title.id}
    assert (found[by_words.id].message, found[by_words.id].snippet) == (1, "Three days in Lisbon?")
    assert (found[by_title.id].message, found[by_title.id].snippet) == (None, None)
    assert found[by_title.id].updated == by_title.updated_at.date()
    assert (await server.search_chats(caller, "porto")).chats[0].message == 3
    assert (await server.search_chats(caller, "madrid")).chats == []


async def test_without_words_the_newest_chats_come(caller, runtime):
    await write_chat(runtime, "old", title="old", updated_at=now() - timedelta(days=3))
    await write_chat(runtime, "new", title="new")
    await write_chat(runtime, "hidden", title="hidden", temporary=True)
    chats = (await server.search_chats(caller)).chats
    assert [chat.title for chat in chats] == ["new", "old"]
    assert chats[1].updated == (now() - timedelta(days=3)).date()


async def test_a_chat_is_listed_once_however_often_it_matches(caller, runtime):
    await write_chat(runtime, *["bread"] * 6, title="bread")
    for number in range(3):
        await write_chat(runtime, f"bread {number}")
    chats = (await server.search_chats(caller, "bread")).chats
    assert len(chats) == len({chat.chat_id for chat in chats}) == 4
    assert len((await server.search_chats(caller, "bread", limit=2)).chats) == 2


async def test_what_the_person_cannot_see_in_their_list_stays_hidden(caller, runtime):
    await write_chat(runtime, "secret bread", title="secret bread", temporary=True)
    await write_chat(runtime, "their bread", title="their bread", user="someone-else")
    shown = await write_chat(runtime, "rolls", "Good rolls")
    other_version = Message(conversation_id=shown.id, user_id="local", role="user", content="bread", parts=[])
    await add(runtime, other_version)
    assert (await server.search_chats(caller, "bread")).chats == []


async def test_a_long_chat_comes_in_pieces(caller, runtime):
    chat = await write_chat(runtime, *[f"text {number}" for number in range(1, 6)], title="Long")
    pieces, start = [], 1
    while start:
        piece = await server.read_chat(caller, chat.id, start=start, limit=2)
        assert (piece.title, piece.total) == ("Long", 5)
        pieces.append([(message.number, message.role, message.text) for message in piece.messages])
        start = piece.next
    assert pieces == [
        [(1, "user", "text 1"), (2, "assistant", "text 2")],
        [(3, "user", "text 3"), (4, "assistant", "text 4")],
        [(5, "user", "text 5")],
    ]
    assert (await server.read_chat(caller, chat.id, start=6)).messages == []


async def test_one_answer_holds_only_as_much_as_other_apps_take(caller, runtime):
    chat = await write_chat(runtime, "a" * 20_000, "b" * 20_000, "c" * 50_000, "d")
    first = await server.read_chat(caller, chat.id)
    assert (len(first.messages), first.next) == (1, 2)
    third = await server.read_chat(caller, chat.id, start=3)
    assert (len(third.messages), third.next) == (1, 4)
    assert len(third.messages[0].text) < 31_000
    assert third.messages[0].text.endswith("[Podium left out the rest. This message has 50,000 characters.]")


async def test_files_and_quoted_passages_are_named_where_they_stand(caller, runtime):
    chat = await write_chat(runtime, "What is this?")
    parts = [
        {"type": "file", "file_id": str(uuid.uuid4()), "name": "lease.pdf"},
        {"type": "quote", "text": "sixty days\nin writing"},
        {"type": "text", "text": "Is that long?"},
        {"type": "reasoning", "text": "hm"},
    ]
    answer = Message(conversation_id=chat.id, parent_id=chat.leaf_id, user_id="local", role="user", parts=parts)
    await add(runtime, answer)
    async with runtime.db.write() as session:
        (await session.merge(chat)).leaf_id = answer.id
    read = await server.read_chat(caller, chat.id, start=2)
    assert read.messages[0].text == "[File: lease.pdf]\n\n> sixty days\n> in writing\n\nIs that long?"


async def test_a_reply_that_is_not_complete_says_so(caller, runtime):
    chat = await write_chat(runtime, "How long?", "About two")
    notes = {
        "complete": "About two",
        "running": "About two\n\n[This reply is still being written.]",
        "stopped": "About two\n\n[This reply broke off here.]",
        "error": "About two\n\n[This reply broke off here.]",
    }
    for status, expected in notes.items():
        async with runtime.db.write() as session:
            await session.execute(update(Message).where(Message.id == chat.leaf_id).values(status=status))
        assert (await server.read_chat(caller, chat.id, start=2)).messages[0].text == expected


async def test_a_chat_that_is_temporary_or_somebody_elses_looks_like_none(caller, runtime):
    hidden = [
        (await write_chat(runtime, "x", temporary=True)).id,
        (await write_chat(runtime, "x", user="someone-else")).id,
        uuid.uuid4(),
    ]
    messages = set()
    for chat_id in hidden:
        with pytest.raises(ToolFailed) as refused:
            await server.read_chat(caller, chat_id)
        messages.add(str(refused.value))
    assert messages == {"There is no such chat. Use search_chats to find one."}


@pytest.fixture
def library(monkeypatch):
    """Stands in for the search in files, and notes what it was asked for."""
    asked = []

    async def search(_runtime, me, question, file_ids, limit=8):
        asked.append((me.user_id, question, set(file_ids), limit))
        passage = types.SimpleNamespace(file_name="lease.pdf", page=3, text="Sixty days.", score=0.5)
        return [types.SimpleNamespace(file_id=id, **vars(passage)) for id in file_ids][:limit]

    monkeypatch.setattr(services, "retrieval", types.SimpleNamespace(search=search), raising=False)
    return asked


async def test_files_are_searched_except_those_of_temporary_chats(caller, runtime, library):
    shown, hidden = await write_chat(runtime, "x"), await write_chat(runtime, "x", temporary=True)
    unsent = await add(runtime, Conversation(user_id="local"))  # it turns temporary with its first message
    files = {
        name: File(user_id=user, name=name, conversation_id=chat, storage_path=name, status="ready")
        for name, user, chat in [
            ("library", "local", None),
            ("in a chat", "local", shown.id),
            ("in a temporary chat", "local", hidden.id),
            ("in a message that is not sent", "local", unsent.id),
            ("somebody else's", "someone-else", None),
        ]
    }
    await add(runtime, *files.values())
    found = await server.search_files(caller, "How long is the notice?", limit=5)
    visible = {files["library"].id, files["in a chat"].id}
    assert library == [("local", "How long is the notice?", visible, 5)]
    assert {passage.file_id for passage in found.passages} == visible
    assert (found.passages[0].file, found.passages[0].page) == ("lease.pdf", 3)

    one = await server.search_files(caller, "x", file_id=files["library"].id)
    assert [passage.file_id for passage in one.passages] == [files["library"].id]
    for name in ("in a temporary chat", "in a message that is not sent", "somebody else's"):
        with pytest.raises(ToolFailed, match="no such file"):
            await server.search_files(caller, "x", file_id=files[name].id)


async def test_without_files_there_is_nothing_to_search(caller, library):
    assert (await server.search_files(caller, "anything")).passages == []
    assert library == []


async def test_memories_are_found_by_a_question_or_listed_newest_first(caller, runtime):
    texts = [("Bakes rye bread", "local", True), ("Lives in Ghent", "local", True)]
    texts += [("Sells bread", "local", False), ("Hates bread", "someone-else", True)]
    for age, (content, user, told) in enumerate(texts):
        times = {"updated_at": now() + timedelta(minutes=age)}
        await add(runtime, Memory(user_id=user, category="context", content=content, is_active=told, **times))
    [found] = (await server.search_memories(caller, "What bread does she bake?")).memories
    assert (found.text, found.category) == ("Bakes rye bread", "context")
    newest = [memory.text for memory in (await server.search_memories(caller)).memories]
    assert newest == ["Lives in Ghent", "Bakes rye bread"]
    assert len((await server.search_memories(caller, limit=1)).memories) == 1


async def test_a_memory_from_another_app_waits_and_carries_the_apps_name(runtime):
    token = await let_in(runtime, name="Claude Desktop")
    async with served(runtime) as address, connect(address, token) as app:
        done = await app.call_tool("save_memory", {"text": " Bakes on Sundays ", "category": "preference"})
        assert "until the user accepts it" in done.content[0].text
        found = await app.call_tool("search_memories", {"query": "bakes"})
        assert found.structured_content == {"memories": []}
        assert (await app.call_tool("save_memory", {"text": "x" * 1_001})).is_error
        assert (await app.call_tool("save_memory", {"text": "x", "category": "gossip"})).is_error
    async with runtime.db.read() as session:
        [memory] = await memories.listed(session, "local")
    assert (memory.content, memory.category) == ("Bakes on Sundays", "preference")
    assert memories.is_waiting(memory) and memories.origin_of(memory) == "Claude Desktop"


async def test_what_podium_remembers_already_does_not_wait(caller, runtime):
    await add(runtime, Memory(user_id="local", category="fact", content="Bakes on Sundays"))
    assert await server.save_memory(caller, "bakes on sundays") == "Podium remembers this already."


async def test_the_models_are_the_chat_models_of_connections_in_use(caller, runtime):
    drawing = {"id": "draw", "name": "Draw", "kind": "image"}
    await add(
        runtime,
        a_connection("Second", ["small", "extra"], position=2),
        a_connection("First", ["small", "big", drawing], position=1),
        a_connection("Off", ["unused"], enabled=False),
        a_connection("Theirs", ["theirs"], user="someone-else"),
    )
    listed = await server.list_models(caller)
    assert [(model.id, model.connection) for model in listed.models] == [
        ("small", "First"),
        ("big", "First"),
        ("extra", "Second"),
    ]
    assert [model.id for model in (await server.list_models(caller, "BI")).models] == ["big"]
    short = await server.list_models(caller, limit=1)
    assert (len(short.models), short.total) == (1, 3)


async def test_a_model_gets_the_question_and_nothing_else(caller, runtime, model):
    """What it costs is counted, like everything else the person pays for."""
    await add(runtime, a_connection())
    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"about": "A baker", "instructions": "Be brief"})
    model.will(TextDelta("Feed "), TextDelta("it."), Usage(input=12, output=4), Done("stop"))
    answered = await server.ask_model(caller, "My starter smells.", model="big")
    assert (answered.model, answered.answer) == ("Big", "Feed it.")
    [request] = model.requests
    assert (request.model.id, request.system, request.tools) == ("big", "", [])
    assert [block.text for turn in request.turns for block in turn.blocks] == ["My starter smells."]
    async with runtime.db.read() as session:
        [used] = await usage.totals(session, "local")
    assert (used.model, used.input, used.output) == ("Big", 12, 4)


async def test_without_a_name_the_persons_usual_model_is_asked(caller, runtime, model):
    connection = await add(runtime, a_connection())
    with pytest.raises(ToolFailed, match="list_models"):
        await server.ask_model(caller, "?")

    def use(name):
        return {"model": {"connection_id": str(connection.id), "model_id": name}}

    await write_chat(runtime, "x", settings=use("small"), updated_at=now() - timedelta(hours=1))
    await write_chat(runtime, "x", settings=use("secret"), temporary=True)
    assert (await server.ask_model(caller, "?")).model == "Small"

    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"default_model": use("big")["model"]})
    assert (await server.ask_model(caller, "?")).model == "Big"


async def test_an_app_that_goes_round_in_circles_is_stopped(caller, runtime, model):
    runtime.asked = Pace(most=2, seconds=3600)
    await add(runtime, a_connection())
    for _ in range(2):
        model.will(TextDelta("Yes"), Done("stop"))
        await server.ask_model(caller, "?", model="big")
    with pytest.raises(ToolFailed, match="Too many questions"):
        await server.ask_model(caller, "?", model="big")
    assert len(model.requests) == 2


async def test_a_connection_that_is_switched_off_is_not_asked(caller, runtime, model):
    connection = await add(runtime, a_connection(enabled=False))
    usual = {"connection_id": str(connection.id), "model_id": "small"}
    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"default_model": usual})
    with pytest.raises(ToolFailed, match="switched Home off.*list_models"):
        await server.ask_model(caller, "?")
    assert model.requests == []


async def test_a_question_that_gets_no_answer_says_why(caller, runtime, model, monkeypatch):
    await add(runtime, a_connection(), a_connection("Locked", ["locked"], key_env="NOT_SET", position=1))
    with pytest.raises(ToolFailed, match="gpt-9.*small, big, locked"):
        await server.ask_model(caller, "?", model="gpt-9")
    with pytest.raises(ToolFailed, match="NOT_SET is not set.*list_models"):
        await server.ask_model(caller, "?", model="locked")
    model.will(ProviderError("no_credit", "Your account has no credit left.", "sk-12345"))
    with pytest.raises(ToolFailed, match="^Your account has no credit left.$"):
        await server.ask_model(caller, "?", model="small")
    model.will(Done("refusal"))
    with pytest.raises(ToolFailed, match="Small gave no answer"):
        await server.ask_model(caller, "?", model="small")
    monkeypatch.setattr(server, "ANSWER_SECONDS", 0.01)
    model.will(asyncio.Event())
    with pytest.raises(ToolFailed, match="Small took too long"):
        await server.ask_model(caller, "?", model="small")


async def test_a_name_that_fits_nothing_lists_only_a_few_models(caller, runtime):
    await add(runtime, a_connection(models=[f"model-{number}" for number in range(300)]))
    with pytest.raises(ToolFailed) as refused:
        await server.ask_model(caller, "?", model="gpt-9")
    assert len(str(refused.value)) < 1_000 and "list_models" in str(refused.value)
