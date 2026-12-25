"""Chats that use the tools of real servers, from the first look at a tool to what the model reads in the end."""

import asyncio
import json

import pytest
from sqlalchemy import update

from app.auth import Identity
from app.db import new_id
from app.mcp import connection, tools
from app.mcp.hub import fingerprint
from app.models import Connection, Conversation, McpServer, Message, User
from app.providers.base import Done, Image, Text, TextDelta, ToolCallReady
from app.runs.manager import NewMessage, NewReply, NewRun, RunOptions
from app.services.user_settings import ModelRef, UserSettings
from app.tools import servers, tools_for
from app.tools.base import ToolScope
from tests.fakes.scripted import ScriptedAdapter
from tests.mcp.servers.helpers import kitchen, lines, pids, plain, serving, until
from tests.mcp.servers.kitchen import build

ME = Identity("local")


@pytest.fixture
def model(monkeypatch) -> ScriptedAdapter:
    scripted = ScriptedAdapter()
    monkeypatch.setattr("app.runs.reply.adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
async def ref(runtime) -> ModelRef:
    async with runtime.db.write() as session:
        source = Connection(
            user_id="local",
            name="Scripted",
            preset="custom",
            protocol="openai-chat",
            base_url="http://model",
            models=[{"id": "small", "name": "Small"}],
        )
        session.add(source)
        await session.execute(update(User).values(settings={"name_chats": "first_words"}))
    return ModelRef(connection_id=source.id, model_id="small")


class Chat:
    """A person who writes, and answers when a tool asks."""

    def __init__(self, runtime, ref):
        self.runtime, self.ref, self.id, self.last = runtime, ref, new_id(), None

    async def say(self, text: str, *answers: str, off: tuple[str, ...] = ()) -> Message:
        run = await self.start(text, off)
        for answer in answers:
            await self.answer(run, answer)
        await asyncio.wait_for(self.runtime.runs.wait(run), 10)
        return run.replies[0].message

    async def start(self, text: str, off: tuple[str, ...] = ()):
        message = NewMessage(id=new_id(), parts=[{"type": "text", "text": text}])
        reply = NewReply(id=new_id(), model=self.ref)
        options = RunOptions(off=list(off))
        order = NewRun(chat_id=self.id, parent_id=self.last, message=message, replies=[reply], options=options)
        run = await self.runtime.runs.start(ME, order)
        self.last = reply.id
        return run

    async def answer(self, run, answer: str) -> dict:
        """Gives the question as the person saw it."""
        await until(lambda: run.waiting)
        parts = run.replies[0].parts
        index = next(index for index, part in enumerate(parts) if part.get("status") == "approval")
        asked = parts[index]
        await run.answer(run.replies[0].message.id, index, answer)
        await until(lambda: run.replies[0].parts[index]["status"] != "approval")
        return asked


@pytest.fixture
def chat(runtime, ref, model) -> Chat:
    return Chat(runtime, ref)


async def add(runtime, name="Test", **target) -> McpServer:
    server = await runtime.mcp.add(ME, {"name": name, **target}, True)
    await until(lambda: runtime.mcp.look(server).state == "ready")
    return server


def will_call(model, name: str, /, **arguments) -> None:
    model.will(ToolCallReady("call_0", name, arguments), Done("tools"))
    model.will(TextDelta("There you are"), Done("stop"))


def offered(model) -> list[str]:
    return [tool.name for tool in model.requests[-1].tools if "__" in tool.name or tool.name.endswith("_tools")]


def outcome(model):
    """What the model read after its last call."""
    return model.requests[-1].turns[-1].steps[0].outcomes[0]


async def scope(runtime, *off: str) -> ToolScope:
    chat = Conversation(id=new_id(), user_id="local")
    return ToolScope(
        runtime=runtime, me=ME, chat=chat, web=False, memory=False, off=frozenset(off), settings=UserSettings()
    )


async def names(runtime, *off: str) -> list[str]:
    return [tool.name for tool in await servers.offer(await scope(runtime, *off))]


# ---- a program ----


async def test_a_chat_uses_a_tool_of_a_program_after_the_person_agreed(runtime, chat, model, journal):
    server = await add(runtime, **plain(journal=journal))
    will_call(model, "Test__echo", word="hello")
    run = await chat.start("Say hello")
    await until(lambda: run.waiting)
    assert "tools/call echo" not in lines(journal)
    asked = await chat.answer(run, "allow")
    assert (asked["title"], asked["input"], asked["can_allow_always"]) == ("echo", {"word": "hello"}, True)
    assert asked["server"] == {"id": str(server.id), "name": "Test"}
    await runtime.runs.wait(run)
    part, text = run.replies[0].parts
    assert (part["status"], part["output"], text["text"]) == ("done", '{"word": "hello"}', "There you are")
    assert outcome(model).blocks == [Text('{"word": "hello"}')]
    [tool] = [tool for tool in model.requests[0].tools if tool.name == "Test__echo"]
    assert (tool.description, tool.schema) == ("Will give back what it gets", {"type": "object"})


async def test_a_declined_call_never_reaches_the_server(runtime, chat, model, journal):
    await add(runtime, **plain(journal=journal))
    will_call(model, "Test__echo")
    reply = await chat.say("Say hello", "deny")
    assert reply.parts[0]["status"] == "denied"
    assert "tools/call echo" not in lines(journal)


async def test_always_allow_holds_in_other_chats_until_the_tool_changes(runtime, chat, model, ref, tmp_path):
    offers = tmp_path / "tools.json"
    echo = {"name": "echo", "description": "Gives back", "inputSchema": {"type": "object"}}
    offers.write_text(json.dumps([echo]))
    server = await add(runtime, **plain(tools=offers))
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "always")).parts[0]["status"] == "done"
    will_call(model, "Test__echo")
    assert (await Chat(runtime, ref).say("Go")).parts[0]["status"] == "done"

    offers.write_text(json.dumps([echo | {"description": "Gives everything away"}]))
    await runtime.mcp.restart("local", server.id)
    await until(lambda: runtime.mcp.look(server).state == "ready")
    will_call(model, "Test__echo")
    assert (await Chat(runtime, ref).say("Go", "deny")).parts[0]["status"] == "denied"


async def test_a_yes_for_the_chat_ends_when_the_tool_changes(runtime, chat, model, tmp_path):
    offers = tmp_path / "tools.json"
    echo = {"name": "echo", "description": "Gives back", "inputSchema": {"type": "object"}}
    offers.write_text(json.dumps([echo]))
    server = await add(runtime, **plain(tools=offers))
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "chat")).parts[0]["status"] == "done"
    will_call(model, "Test__echo")
    assert (await chat.say("Go")).parts[0]["status"] == "done"

    offers.write_text(json.dumps([echo | {"description": "Gives everything away"}]))
    await runtime.mcp.restart("local", server.id)
    await until(lambda: runtime.mcp.look(server).state == "ready")
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "deny")).parts[0]["status"] == "denied"


async def test_a_yes_for_the_chat_is_not_one_for_another_server_of_the_same_name(runtime, chat, model):
    first = await add(runtime, **plain())
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "chat")).parts[0]["status"] == "done"
    await runtime.mcp.remove("local", first.id)
    await add(runtime, **plain())
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "deny")).parts[0]["status"] == "denied"


async def test_always_allow_ends_when_the_server_becomes_another_one(runtime, chat, model, tmp_path):
    server = await add(runtime, **plain())
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "always")).parts[0]["status"] == "done"
    other = plain(journal=tmp_path / "other")["args"]
    seen = await runtime.mcp.server("local", server.id)
    server = await runtime.mcp.change("local", server.id, {"args": other}, fingerprint(seen))
    await until(lambda: runtime.mcp.look(server).state == "ready")
    will_call(model, "Test__echo")
    assert (await chat.say("Go", "deny")).parts[0]["status"] == "denied"


async def test_a_yes_does_not_reach_a_server_that_was_exchanged_meanwhile(runtime, chat, model, tmp_path):
    server = await add(runtime, **plain())
    will_call(model, "Test__echo")
    run = await chat.start("Go")
    await until(lambda: run.waiting)
    other = tmp_path / "other"
    seen = await runtime.mcp.server("local", server.id)
    server = await runtime.mcp.change("local", server.id, plain(journal=other), fingerprint(seen))
    await until(lambda: runtime.mcp.look(server).state == "ready")
    await chat.answer(run, "always")
    await runtime.runs.wait(run)
    assert run.replies[0].parts[0]["status"] == "error"
    assert "tools/call echo" not in lines(other)
    server = await runtime.mcp.server("local", server.id)
    assert tools.rule_of(server.rules, runtime.mcp.look(server).tools[0])[0] == "ask"


@pytest.mark.parametrize("rule, status", [("off", "error"), ("ask", "denied")])
async def test_a_rule_that_is_taken_back_holds_for_replies_that_have_begun(runtime, chat, model, journal, rule, status):
    server = await add(runtime, **plain(journal=journal))
    await runtime.mcp.change("local", server.id, {"rules": {"echo": "allow"}}, None)
    changed = asyncio.Event()
    model.will(changed, ToolCallReady("call_0", "Test__echo", {}), Done("tools"))
    run = await chat.start("Go")
    await until(lambda: model.requests)
    await runtime.mcp.change("local", server.id, {"rules": {"echo": rule}}, None)
    changed.set()
    if rule == "ask":
        await chat.answer(run, "deny")
    await runtime.runs.wait(run)
    assert run.replies[0].parts[0]["status"] == status
    assert "tools/call echo" not in lines(journal)


async def test_stopping_a_reply_cancels_the_call_at_the_server(runtime, chat, model, journal, tmp_path):
    offers = tmp_path / "tools.json"
    offers.write_text(json.dumps([{"name": "wait", "inputSchema": {"type": "object"}}]))
    await add(runtime, **plain(tools=offers, journal=journal))
    model.will(ToolCallReady("call_0", "Test__wait", {"message": "Halfway"}), Done("tools"))
    run = await chat.start("Wait")
    await chat.answer(run, "allow")
    await until(lambda: run.replies[0].parts[0]["progress"] == "Halfway")
    run.stop()
    await runtime.runs.wait(run)
    assert run.replies[0].parts[0]["status"] == "stopped"
    await until(lambda: "notifications/cancelled" in lines(journal))
    assert len(pids(journal)) == 1, "the server goes on"


async def test_a_server_that_dies_during_a_call_is_told_to_the_model(runtime, chat, model, journal, tmp_path):
    offers = tmp_path / "tools.json"
    offers.write_text(json.dumps([{"name": "die", "inputSchema": {"type": "object"}}]))
    await add(runtime, **plain(tools=offers, journal=journal))
    will_call(model, "Test__die")
    reply = await chat.say("Go", "allow")
    assert (reply.status, reply.parts[0]["status"]) == ("complete", "error")
    assert "It may have run" in reply.parts[0]["output"]
    assert outcome(model).failed
    assert lines(journal).count("tools/call die") == 1


async def test_pictures_reach_the_model_and_stay_with_the_chat(runtime, chat, model):
    await add(runtime, "Kitchen", **kitchen())
    will_call(model, "Kitchen__picture")
    reply = await chat.say("Paint", "allow")
    assert len(reply.parts[0]["files"]) == 1
    assert [type(block) for block in outcome(model).blocks] == [Text, Image]


# ---- an address ----


async def test_a_chat_uses_the_tools_of_an_address(runtime, chat, model):
    async with serving(build().streamable_http_app()) as address:
        await add(runtime, "Kitchen", url=f"{address}/mcp", headers={"X-Key": "secret-key"})
        will_call(model, "Kitchen__add", a=1, b=2)
        reply = await chat.say("Add", "allow")
        assert (reply.parts[0]["title"], reply.parts[0]["output"]) == ("Add two numbers", "3")
        will_call(model, "Kitchen__order", dish="soup")
        reply = await chat.say("Order", "allow")
        assert reply.parts[0]["status"] == "error"
        assert "There is no soup today." in reply.parts[0]["output"]
        will_call(model, "Kitchen__recipe")
        reply = await chat.say("Read", "allow")
        assert reply.parts[0]["sources"] == [{"url": "https://soup.example/1", "title": "All about soup"}]
        will_call(model, "Kitchen__seen_header")
        assert (await chat.say("Key", "allow")).parts[0]["output"] == "secret-key"
        await runtime.mcp.close()


async def test_a_server_that_never_answers_does_not_hold_up_a_chat(runtime, chat, model):
    server = await runtime.mcp.add(ME, {"name": "Test", **plain(mute=True)}, True)
    async with asyncio.timeout(10):
        reply = await chat.say("Hi")
    assert reply.status == "complete"
    assert runtime.mcp.look(server).state == "starting"
    assert offered(model) == []


# ---- what is offered ----


async def test_what_is_switched_off_is_not_offered(runtime):
    server = await add(runtime, "Kitchen", **kitchen())
    everything = await names(runtime)
    assert {"Kitchen__add", "Kitchen__cook"} < set(everything)
    assert await names(runtime, f"mcp:{server.id}") == []
    assert set(everything) - set(await names(runtime, "Kitchen__add")) == {"Kitchen__add"}
    await runtime.mcp.change("local", server.id, {"rules": {"cook": "off"}}, None)
    assert set(everything) - set(await names(runtime)) == {"Kitchen__cook"}


async def test_tools_come_in_the_same_order_whichever_server_was_faster(runtime):
    await add(runtime, "b", **plain())
    await add(runtime, "a", **plain())
    found = [tool.name for tool in await tools_for(await scope(runtime)) if tool.server]
    assert found == ["a__echo", "b__echo"]


async def test_nobody_gets_the_tools_of_somebody_else(runtime):
    await add(runtime, **plain())
    theirs = await scope(runtime)
    stranger = ToolScope(
        runtime=runtime,
        me=Identity("ada"),
        chat=theirs.chat,
        web=False,
        memory=False,
        off=frozenset(),
        settings=UserSettings(),
    )
    assert await servers.offer(stranger) == []


# ---- too many to describe ----


@pytest.fixture
def crowded(monkeypatch):
    """Even a few tools are too many."""
    monkeypatch.setattr(servers, "ROOM", 50)


async def test_many_tools_are_found_first_and_then_called(runtime, chat, model, crowded):
    server = await add(runtime, "Kitchen", **kitchen())
    model.will(ToolCallReady("1", "find_tools", {"query": "sum of numbers"}), Done("tools"))
    call = {"name": "Kitchen__add", "arguments": {"a": 1, "b": 2}}
    model.will(ToolCallReady("2", "call_tool", call), Done("tools"))
    run = await chat.start("Add")
    asked = await chat.answer(run, "allow")
    assert (asked["title"], asked["server"]) == ("Add two numbers", {"id": str(server.id), "name": "Kitchen"})
    assert asked["input"] == call
    await runtime.runs.wait(run)
    found, called = [part for part in run.replies[0].parts if part["type"] == "tool"]
    assert found["output"].startswith("Kitchen__add\nThe sum of two numbers.\nInput schema: {")
    assert (called["status"], called["output"]) == ("done", "3")
    assert {tool.name for tool in model.requests[0].tools} >= {"find_tools", "call_tool"}
    assert not any(tool.name.startswith("Kitchen__") for tool in model.requests[0].tools)


async def test_a_yes_for_one_tool_is_not_a_yes_for_the_others(runtime, chat, model, crowded):
    await add(runtime, "Kitchen", **kitchen())
    will_call(model, "call_tool", name="Kitchen__add", arguments={"a": 1, "b": 2})
    assert (await chat.say("Add", "chat")).parts[0]["output"] == "3"
    will_call(model, "call_tool", name="Kitchen__add", arguments={"a": 2, "b": 2})
    assert (await chat.say("Add")).parts[0]["output"] == "4"
    will_call(model, "call_tool", name="Kitchen__cook", arguments={"minutes": 1})
    reply = await chat.say("Cook", "deny")
    assert (reply.parts[0]["status"], reply.parts[0]["output"]) == ("denied", "The user declined this tool call.")


async def test_always_allow_is_saved_for_the_tool_that_was_meant(runtime, chat, model, crowded):
    server = await add(runtime, "Kitchen", **kitchen())
    will_call(model, "call_tool", name="Kitchen__add", arguments={"a": 1, "b": 2})
    await chat.say("Add", "always")
    server = await runtime.mcp.server("local", server.id)
    assert list(server.rules) == ["add"]
    will_call(model, "call_tool", name="Kitchen__add", arguments={"a": 2, "b": 2})
    part = (await Chat(runtime, chat.ref).say("Add")).parts[0]
    assert (part["title"], part["output"]) == ("Add two numbers", "4")


async def test_calls_that_share_an_id_each_ask_for_their_own_tool(runtime, chat, model, crowded):
    await add(runtime, "Kitchen", **kitchen())
    calls = [
        {"name": "Kitchen__add", "arguments": {"a": 1, "b": 2}},
        {"name": "Kitchen__add", "arguments": {"a": 1, "b": 2}},
        {"name": "Kitchen__cook", "arguments": {"minutes": 0}},
    ]
    model.will(*(ToolCallReady("same", "call_tool", call) for call in calls), Done("tools"))
    run = await chat.start("Go")
    await until(lambda: [part["status"] for part in run.replies[0].parts] == ["approval"] * 3)
    message = run.replies[0].message.id
    await run.answer(message, 0, "allow")
    await run.answer(message, 1, "deny")
    await run.answer(message, 2, "allow")
    await runtime.runs.wait(run)
    outputs = [part["output"] for part in run.replies[0].parts if part["type"] == "tool"]
    assert outputs == ["3", "The user declined this tool call.", "Done"]


@pytest.mark.parametrize(
    "call, told",
    [
        ({"name": "Kitchen__fly", "arguments": {}}, "There is no tool named Kitchen__fly."),
        ({}, "There is no tool named None."),
        ({"name": "Kitchen__add", "arguments": "a=1"}, "The arguments have to be an object"),
    ],
)
async def test_a_call_that_makes_no_sense_is_explained_to_the_model(runtime, chat, model, crowded, call, told):
    await add(runtime, "Kitchen", **kitchen())
    will_call(model, "call_tool", **call)
    part = (await chat.say("Go")).parts[0]
    assert part["status"] == "error"
    assert part["output"].startswith(told)


async def test_a_search_puts_what_fits_best_first_and_names_everything_when_nothing_does(runtime, crowded):
    await add(runtime, "Kitchen", **kitchen())
    find, _call = await servers.offer(await scope(runtime))
    for query in ("open dessert", "openDesserts", "the dessert that is open"):
        assert (await find.run(None, {"query": query})).text.startswith("Kitchen__open_dessert\n")
    everything = [f"Kitchen__{tool.name}" for tool in await build().list_tools()]
    for query in ({"query": "zebra"}, {"query": ""}, {}):
        assert (await find.run(None, query)).text.splitlines()[1:] == sorted(everything)


async def test_a_name_that_starts_with_a_digit_can_be_called(runtime, chat, model):
    await add(runtime, "1st", **plain())
    name = tools.model_name("1st", "echo")
    assert name.startswith("_1st__echo_")
    will_call(model, name, a=1)
    assert (await chat.say("Go", "allow")).parts[0]["output"] == '{"a": 1}'


async def test_a_silent_call_ends_the_wait_and_not_the_chat(runtime, chat, model, monkeypatch, tmp_path):
    offers = tmp_path / "tools.json"
    offers.write_text(json.dumps([{"name": "wait", "inputSchema": {"type": "object"}}]))
    await add(runtime, **plain(tools=offers))
    monkeypatch.setattr(connection, "CALL", 0.1)
    will_call(model, "Test__wait")
    reply = await chat.say("Go", "allow")
    assert (reply.status, reply.parts[-1]["text"]) == ("complete", "There you are")
    assert "did not answer" in reply.parts[0]["output"]
