"""Replies: made on the server, followed from anywhere, saved as they grow."""

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, func, select, update

from app import tools
from app.auth import Identity
from app.db import new_id
from app.errors import Problem
from app.models import Connection, Conversation, File, Memory, Message, Project, Skill, UsageDay, User
from app.providers.base import (
    Done,
    Image,
    ImageMade,
    Learned,
    ProviderError,
    ProviderSearch,
    ReasoningDelta,
    ReplyTurn,
    Source,
    Sources,
    Text,
    TextDelta,
    ToolCallReady,
    ToolCallStarted,
    Usage,
    UserTurn,
)
from app.runs import context, manager, tokens
from app.runs.manager import NewChat, NewMessage, NewReply, NewRun, RunOptions
from app.runs.parts import MessageOut
from app.runs.reply import MAX_RESULT
from app.services import chats, files, usage
from app.services.user_settings import ModelRef
from app.tools.base import Tool, ToolFailed, ToolResult
from tests.fakes.scripted import ScriptedAdapter

ME = Identity("local")
PNG = b"\x89PNG\r\n\x1a\n" + bytes(20)


@pytest.fixture
def model(monkeypatch) -> ScriptedAdapter:
    scripted = ScriptedAdapter()
    monkeypatch.setattr("app.runs.reply.adapter_for", lambda _protocol: scripted)
    monkeypatch.setattr("app.services.ask.adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
async def ref(runtime) -> ModelRef:
    """A connection with one model, and chats that keep their first words as a name."""
    price = {"input": 1.0, "output": 10.0, "cached": 0.1}
    async with runtime.db.write() as session:
        connection = Connection(
            user_id="local",
            name="Scripted",
            preset="custom",
            protocol="openai-chat",
            base_url="http://model",
            models=[{"id": "small", "name": "Small", "context": 32_000, "price": price}],
        )
        session.add(connection)
        await session.execute(update(User).values(settings={"name_chats": "first_words"}))
    return ModelRef(connection_id=connection.id, model_id="small")


class Chat:
    """Sends messages the way the browser does, and puts the frames together the same way."""

    def __init__(self, runtime, ref, **chat):
        self.runtime, self.ref = runtime, ref
        self.id, self.new = new_id(), NewChat(**chat)
        self.last: uuid.UUID | None = None

    async def start(self, text: str | None, *, after="last", parts=None, replies=1, me=ME, time_zone="UTC", **options):
        parent = self.last if after == "last" else after
        message = None
        if text is not None or parts:
            message = NewMessage(id=new_id(), parts=parts or [{"type": "text", "text": text}])
        answers = [NewReply(id=new_id(), model=self.ref) for _ in range(replies)]
        order = NewRun(
            chat_id=self.id,
            chat=self.new,
            parent_id=parent,
            message=message,
            replies=answers,
            options=RunOptions(**options),
            time_zone=time_zone,
        )
        run = await self.runtime.runs.start(me, order)
        self.last = answers[0].id
        return run

    async def say(self, text, **options) -> dict:
        """The finished reply, as a browser that watched has it."""
        run = await self.start(text, **options)
        seen = await follow(run)
        return seen[str(run.replies[0].message.id)]

    async def saved(self) -> list[Message]:
        async with self.runtime.db.read() as session:
            query = select(Message).where(Message.conversation_id == self.id).order_by(Message.seq)
            return list(await session.scalars(query))


@pytest.fixture
def chat(runtime, ref, model) -> Chat:
    return Chat(runtime, ref)


async def frames_of(run) -> list[dict]:
    return [json.loads(event.removeprefix("data: ")) async for event in run.feed.watch()]


async def follow(run) -> dict[str, dict]:
    """The messages, put together from the frames the way the browser does it."""
    first, *frames, last = await asyncio.wait_for(frames_of(run), 10)
    assert (first["type"], last["type"]) == ("snapshot", "end")
    messages = {message["id"]: message for message in first["messages"]}
    for frame in frames:
        match frame["type"]:
            case "text":
                messages[frame["id"]]["parts"][frame["index"]]["text"] += frame["text"]
            case "part":
                parts = messages[frame["id"]]["parts"]
                assert frame["index"] <= len(parts)
                parts[frame["index"] : frame["index"] + 1] = [frame["part"]]
            case "message":
                if frame["message"]["status"] == "complete":
                    assert messages[frame["message"]["id"]]["parts"] == frame["message"]["parts"]
                messages[frame["message"]["id"]] = frame["message"]
    return messages


async def test_a_message_is_answered_streamed_and_saved(chat, model):
    model.will(TextDelta("Hel"), TextDelta("lo"), Usage(input=100, output=20, cached=40), Done("stop"))
    reply = await chat.say("Hi there")
    assert reply["status"] == "complete"
    assert reply["parts"] == [{"type": "text", "text": "Hello", "step": 0}]
    question, answer = await chat.saved()
    assert (question.content, answer.content) == ("Hi there", "Hello")
    assert answer.parent_id == question.id
    assert answer.model["connection"] == "Scripted" and answer.model["name"] == "Small"
    assert answer.usage["cost"] == pytest.approx((60 * 1.0 + 40 * 0.1 + 20 * 10.0) / 1e6)
    assert answer.usage["context"] == 120
    assert answer.usage["ttft_ms"] >= 0


async def test_what_a_browser_builds_from_the_frames_is_what_was_saved(chat, model, offer):
    offer(tool("look", "found it"))
    model.will(
        ReasoningDelta("Let me"),
        ReasoningDelta(" think"),
        ReasoningDelta("Next", block=1),
        TextDelta("\n\nLooking."),
        ToolCallStarted("c1", "look"),
        ToolCallReady("c1", "look", {"q": "x"}),
        Usage(input=10, output=5),
        Done("tools", replay=["signed"]),
    )
    model.will(TextDelta("Here"), 0.03, TextDelta(" it is."), Sources([Source("https://a.example", "A")]), Done("stop"))
    reply = await chat.say("Find it")
    saved = (await chat.saved())[-1]
    assert saved.parts == reply["parts"]
    assert MessageOut(**reply).model_dump(mode="json")["parts"] == reply["parts"], "a part has all its fields"
    assert [part["type"] for part in saved.parts] == ["reasoning", "text", "tool", "text", "sources"]
    assert saved.parts[0]["text"] == "Let me think\n\nNext"
    assert saved.parts[0]["ms"] is not None
    assert saved.parts[1]["text"] == "Looking."
    assert saved.content == "Looking.\n\nHere it is."


async def test_a_reply_goes_on_when_nobody_watches(chat, model):
    go = asyncio.Event()
    model.will(TextDelta("one "), go, TextDelta("two"), Done("stop"))
    run = await chat.start("Hi")
    watching = run.feed.watch()
    await anext(watching)
    await watching.aclose()  # the tab was closed
    go.set()
    await run.runtime.runs.wait(run)
    assert (await chat.saved())[-1].content == "one two"


async def test_a_second_browser_first_gets_everything_so_far(chat, model):
    go = asyncio.Event()
    model.will(TextDelta("one "), go, TextDelta("two"), Done("stop"))
    run = await chat.start("Hi")
    await until(lambda: run.replies[0].parts)
    late = asyncio.create_task(follow(run))
    await asyncio.sleep(0)
    go.set()
    messages = await late
    assert messages[str(run.replies[0].message.id)]["parts"][0]["text"] == "one two"
    assert len(messages) == 2, "the question comes along"


async def test_stopping_keeps_what_was_written_and_ends_the_request(chat, model):
    model.will(TextDelta("half a"), asyncio.Event())
    run = await chat.start("Hi")
    await until(lambda: run.replies[0].parts)
    run.stop()
    reply = (await follow(run))[str(run.replies[0].message.id)]
    assert (reply["status"], reply["parts"][0]["text"]) == ("stopped", "half a")
    assert (await chat.saved())[-1].status == "stopped"
    assert model.closed == 1


async def test_stopping_before_anything_began_still_ends_the_reply(chat):
    run = await chat.start("Hi")
    run.stop()
    await follow(run)
    assert (await chat.saved())[-1].status == "stopped"


async def test_a_reply_that_grows_is_saved_on_the_way(chat, model, monkeypatch):
    monkeypatch.setattr("app.runs.manager.SAVE_SECONDS", 0.01)
    model.will(TextDelta("safe"), asyncio.Event())
    run = await chat.start("Hi")

    async def is_saved():
        saved = (await chat.saved())[-1]
        return saved.status == "running" and saved.content == "safe"

    async with asyncio.timeout(5):
        while not await is_saved():
            await asyncio.sleep(0.01)
    run.stop()
    await follow(run)


async def test_a_finished_reply_is_saved_when_the_save_on_the_way_is_cut_off(chat, model, runtime, monkeypatch):
    monkeypatch.setattr("app.runs.manager.SAVE_SECONDS", 0.02)
    model.will(TextDelta("first"), Done("stop"))
    model.will(TextDelta("second"), 0.3, Done("stop"))
    run = await chat.start("Hi", replies=2)
    replies = [reply.message for reply in run.replies]
    while all(reply.status == "running" for reply in replies):
        await asyncio.sleep(0)
    async with runtime.db.write():  # the regular save waits for its turn until the run is over
        while any(reply.status == "running" for reply in replies):
            await asyncio.sleep(0.001)
    await runtime.runs.wait(run)
    saved = {(message.status, message.content) for message in (await chat.saved())[1:]}
    assert saved == {("complete", "first"), ("complete", "second")}


async def test_a_save_that_fails_is_tried_again(chat, model, runtime, monkeypatch, caplog):
    monkeypatch.setattr("app.runs.manager.SAVE_SECONDS", 0.02)
    go = asyncio.Event()
    model.will(TextDelta("Hello"), go, Done("stop"))
    run = await chat.start("Hi")
    write, failures = runtime.db.write, iter([OSError("disk full")])

    def failing_once():
        if failure := next(failures, None):
            raise failure
        return write()

    monkeypatch.setattr(runtime.db, "write", failing_once)
    while (await chat.saved())[-1].content != "Hello":
        await asyncio.sleep(0.01)
    assert run.replies[0].message.status == "running"
    assert "disk full" in caplog.text
    go.set()
    await runtime.runs.wait(run)


async def test_after_a_crash_unfinished_replies_are_marked_as_cut_off(chat, model, runtime):
    await chat.say("Hi")
    async with runtime.db.write() as session:
        await session.execute(update(Message).where(Message.role == "assistant").values(status="running"))
    await runtime.runs.sweep()
    saved = (await chat.saved())[-1]
    assert saved.status == "interrupted" and saved.finished_at is not None


async def test_closing_podium_saves_the_reply_as_cut_off(chat, model, runtime):
    model.will(TextDelta("half"), asyncio.Event())
    run = await chat.start("Hi")
    await until(lambda: run.replies[0].parts)
    await runtime.runs.close()
    saved = (await chat.saved())[-1]
    assert (saved.status, saved.content) == ("interrupted", "half")


def failing(times: int, write):
    """A database that refuses to be written to, so many times."""
    failures = iter([OSError("disk full")] * times)

    def write_or_fail():
        if failure := next(failures, None):
            raise failure
        return write()

    return write_or_fail


async def test_the_last_save_is_tried_again_so_a_finished_reply_is_not_lost(chat, model, runtime, monkeypatch, caplog):
    monkeypatch.setattr("app.runs.manager.SAVE_AGAIN", (0, 0, 0))
    model.will(TextDelta("Hello"), Done("stop"))
    run = await chat.start("Hi")
    monkeypatch.setattr(runtime.db, "write", failing(2, runtime.db.write))
    reply = (await follow(run))[str(run.replies[0].message.id)]
    saved = (await chat.saved())[-1]
    assert (reply["status"], saved.status, saved.content) == ("complete", "complete", "Hello")
    assert "disk full" in caplog.text


async def test_the_person_is_told_when_a_reply_cannot_be_saved_at_all(chat, model, runtime, monkeypatch):
    monkeypatch.setattr("app.runs.manager.SAVE_AGAIN", (0,))
    model.will(TextDelta("Hello"), Done("stop"))
    run = await chat.start("Hi")
    monkeypatch.setattr(runtime.db, "write", failing(9, runtime.db.write))
    reply = (await follow(run))[str(run.replies[0].message.id)]
    assert (reply["status"], reply["error"]["kind"]) == ("error", "not_saved")
    assert reply["parts"][0]["text"] == "Hello", "there is still something to copy"


async def test_the_next_message_waits_for_the_last_save_instead_of_being_refused(chat, model):
    model.will(TextDelta("Hello"), Done("stop"))
    run = await chat.start("Hi")
    async for event in run.feed.watch():
        if json.loads(event.removeprefix("data: "))["type"] == "message":
            break  # a browser sends what is waiting as soon as it has this
    await chat.say("And?")
    assert [message.status for message in await chat.saved()] == ["complete"] * 4


async def test_a_question_that_waited_in_a_crash_is_not_asked_for_ever(chat, model, offer, runtime):
    offer(tool("send", "sent", rule="ask"))
    will_call(model, "send")
    run = await chat.start("Send it")
    await until(lambda: run.waiting)
    await run._save()
    await runtime.runs.sweep()
    assert (await chat.saved())[-1].parts[0]["status"] == "stopped"
    run.stop()
    await follow(run)


# ---- what cannot be stored as it came ----


async def test_a_character_that_comes_in_two_halves_is_put_together(chat, model):
    model.will(TextDelta("Hi \ud83d"), TextDelta("\ude00 there"), Done("stop"))
    reply = await chat.say("Hi")
    assert reply["parts"][0]["text"] == (await chat.saved())[-1].content == "Hi \U0001f600 there"


async def test_a_reply_is_saved_whatever_signs_are_in_it(chat, model, offer):
    offer(tool("look", "a\x00b \udc00"))
    model.will(ToolCallReady("1", "look", {"n": float("nan"), "\x00": "\ud83d"}), Done("tools", replay=["\x00"]))
    model.will(TextDelta("x\x00y"), Done("stop"))
    run = await chat.start("zero \x00")
    frames = "".join([event async for event in run.feed.watch()])
    assert "NaN" not in frames and frames.encode()
    question, saved = await chat.saved()
    assert (question.content, saved.status, saved.content) == ("zero ", "complete", "xy")
    assert (saved.parts[0]["input"], saved.parts[0]["output"]) == ({"n": None, "": "\ufffd"}, "ab \ufffd")


# ---- failures ----


async def test_a_providers_refusal_is_kept_with_what_was_written(chat, model):
    model.will(TextDelta("So far"), ProviderError("rate_limit", "Slow down.", "tpm exceeded", retry_after=12))
    reply = await chat.say("Hi")
    assert reply["status"] == "error"
    assert reply["error"] == {
        "kind": "rate_limit",
        "message": "Slow down.",
        "detail": "tpm exceeded",
        "retry_after": 12,
    }
    assert (await chat.saved())[-1].content == "So far"


async def test_a_stream_that_just_ends_is_an_error_and_its_tool_calls_do_not_run(chat, model, offer):
    ran = []
    offer(tool("danger", "done", ran))
    model.will(TextDelta("I will"), ToolCallStarted("c", "danger"), ToolCallReady("c", "danger", {}))
    reply = await chat.say("Hi")
    assert reply["error"]["kind"] == "interrupted"
    assert "Scripted" in reply["error"]["message"]
    assert ran == []


async def test_a_crash_inside_podium_is_said_without_details(chat, model, caplog):
    model.will(RuntimeError("secret sk-1"))
    reply = await chat.say("Hi")
    assert reply["error"]["kind"] == "crash"
    assert "sk-1" not in json.dumps(reply) and "sk-1" in caplog.text


async def test_a_connection_whose_key_is_missing_is_refused_before_anything_is_saved(chat, runtime):
    async with runtime.db.write() as session:
        await session.execute(update(Connection).values(key_env="NOT_SET_API_KEY"))
    with pytest.raises(Problem, match="NOT_SET_API_KEY is not set"):
        await chat.start("Hi")
    assert await chat.saved() == []


async def test_when_the_chat_is_too_long_older_messages_are_left_out(chat, model):
    for number in range(4):
        model.will(TextDelta("a" * 2_000), Done("stop"))
        await chat.say(f"{number}" * 2_000)
    model.requests.clear()
    too_long = ProviderError("context_too_long", "Too long.")
    model.will(too_long)
    model.will(too_long)
    model.will(TextDelta("fine"), Done("stop"))
    reply = await chat.say("last question")
    assert reply["status"] == "complete"
    sizes = [len(request.turns) for request in model.requests]
    assert sizes[0] == 9 and sizes[0] > sizes[1] > sizes[2] >= 1
    assert isinstance(model.requests[-1].turns[0], UserTurn)
    assert "last question" in model.requests[-1].turns[-1].blocks[-1].text


async def test_the_reader_is_told_what_a_small_model_did_not_see(chat, model, runtime):
    async with runtime.db.write() as session:
        await session.execute(update(Connection).values(models=[{"id": "small", "name": "Small", "context": 2_000}]))
    for _ in range(3):
        model.will(TextDelta("a" * 2_000), Done("stop"))
        reply = await chat.say("b" * 2_000)
    notice = reply["parts"][0]
    assert notice["type"] == "notice" and notice["kind"] == "left_out"
    assert "longer than Small can read" in notice["text"]


async def test_the_reader_is_told_the_last_number_when_the_model_reads_even_less(chat, model):
    for number in range(6):
        model.will(TextDelta("a" * 2_000), Done("stop"))
        await chat.say(f"{number}" * 2_000)
    model.requests.clear()
    for _ in range(2):
        model.will(ProviderError("context_too_long", "Too long."))
    model.will(TextDelta("fine"), Done("stop"))
    reply = await chat.say("last question")
    left_out = [13 - len(request.turns) for request in model.requests]
    assert 0 < left_out[1] < left_out[2]
    assert f"the first {left_out[2]} messages" in reply["parts"][0]["text"]


async def test_the_length_limit_is_explained(chat, model):
    model.will(TextDelta("And then"), Done("length"))
    assert (await chat.say("Go on"))["parts"][-1]["kind"] == "length"


# ---- tools ----


def tool(name, answer="", ran=None, **options) -> Tool:
    async def run(_context, input):
        if ran is not None:
            ran.append(input)
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, ToolResult) else ToolResult(answer)

    schema = {"type": "object", "properties": {}}
    return Tool(name=name, title=f"Using {name}", description=name, schema=schema, run=run, **options)


@pytest.fixture
def offer(monkeypatch):
    offered = []

    async def source(_scope, _session):
        return offered

    monkeypatch.setattr(tools, "BUILT_IN", [source])
    return offered.append


def will_call(model, *names, **input):
    calls = [event for name in names for event in (ToolCallStarted(name, name), ToolCallReady(name, name, input))]
    model.will(*calls, Done("tools", replay=[f"calls {len(names)}"]))


async def test_the_model_reads_what_its_tool_found_and_answers(chat, model, offer):
    ran = []
    offer(tool("look", "42", ran))
    will_call(model, "look", q="life")
    model.will(TextDelta("It is 42."), Done("stop"))
    reply = await chat.say("What is it?")
    assert ran == [{"q": "life"}]
    part = reply["parts"][0]
    assert (part["status"], part["output"], part["input"]) == ("done", "42", {"q": "life"})
    assert part["title"] == "Using look"
    step = model.requests[1].turns[-1].steps[0]
    assert step.outcomes[0].blocks == [Text("42")]
    assert step.replay == ["calls 1"]


async def test_tools_run_side_by_side(chat, model, offer):
    both = asyncio.Barrier(2)

    async def meet(_context, _input):
        await asyncio.wait_for(both.wait(), 5)
        return ToolResult("met")

    schema = {"type": "object"}
    offer(Tool("a", "A", "a", schema, meet))
    offer(Tool("b", "B", "b", schema, meet))
    will_call(model, "a", "b")
    reply = await chat.say("Go")
    assert [part["output"] for part in reply["parts"][:2]] == ["met", "met"]


@pytest.mark.parametrize(
    ("answer", "told"),
    [(ToolFailed("No such page."), "No such page."), (ValueError("secret"), "The tool crashed (ValueError).")],
)
async def test_a_failed_tool_is_told_to_the_model_which_goes_on(chat, model, offer, answer, told):
    offer(tool("look", answer))
    will_call(model, "look")
    reply = await chat.say("Go")
    assert reply["status"] == "complete"
    assert (reply["parts"][0]["status"], reply["parts"][0]["output"]) == ("error", told)
    assert model.requests[1].turns[-1].steps[0].outcomes[0].failed


async def test_a_made_up_tool_and_broken_arguments_are_told_to_the_model(chat, model, offer):
    ran = []
    offer(tool("look", "x", ran))
    model.will(ToolCallReady("1", "fly", {}), ToolCallReady("2", "look", {}, broken='{"q": '), Done("tools"))
    reply = await chat.say("Go")
    assert "no tool named fly" in reply["parts"][0]["output"]
    assert "not a JSON object" in reply["parts"][1]["output"]
    assert ran == []


async def test_a_very_long_result_is_cut_and_says_so(chat, model, offer):
    offer(tool("look", "x" * (MAX_RESULT + 5)))
    will_call(model, "look")
    output = (await chat.say("Go"))["parts"][0]["output"]
    assert output.endswith("[Cut here: 5 more characters]")


async def test_a_tool_that_gave_nothing_back_has_still_finished(chat, model, offer):
    offer(tool("look", ""))
    will_call(model, "look")
    await chat.say("Go")
    await chat.say("And?")
    outcome = model.requests[-1].turns[1].steps[0].outcomes[0]
    assert (outcome.blocks, outcome.failed) == ([Text("")], False)


@pytest.mark.parametrize("before", [[], [ReasoningDelta("Hm.")]])
async def test_an_answer_without_a_word_says_so(chat, model, before):
    model.will(*before, Done("stop"))
    reply = await chat.say("Hello?")
    assert (reply["status"], reply["parts"][-1]["type"], reply["parts"][-1]["kind"]) == ("complete", "notice", "empty")


async def test_a_tool_that_did_all_there_is_to_do_needs_no_word_afterwards(chat, model, offer):
    offer(tool("send", "sent"))
    will_call(model, "send")
    model.will(Done("stop"))
    assert [part["type"] for part in (await chat.say("Send it"))["parts"]] == ["tool"]


async def test_a_model_that_never_stops_writing_is_stopped(chat, model, monkeypatch):
    monkeypatch.setattr("app.runs.reply.MAX_LENGTH", 100)
    model.will(ReasoningDelta("a" * 60), *[TextDelta("b" * 30)] * 1_000, Done("stop"))
    reply = await chat.say("Go")
    assert (reply["status"], reply["error"]["kind"]) == ("error", "bad_response")
    assert reply["parts"][1]["text"] == "b" * 30


async def test_a_tool_knows_what_the_model_has_read_before_the_call(chat, model, offer):
    heard = []

    async def look(context, _input):
        heard.append(context.heard())
        return ToolResult("See https://b.example/2")

    offer(replace(tool("look"), run=look))
    will_call(model, "look")
    will_call(model, "look")
    await chat.say("Try https://a.example/1")
    assert [each.from_elsewhere for each in heard] == [False, True]
    assert "a.example/1" in heard[0].text and "b.example/2" in heard[1].text


async def test_a_tool_that_is_cut_off_from_inside_does_not_stop_the_reply(chat, model, offer):
    offer(tool("look", asyncio.CancelledError("Cancelled by cancel scope 7f")))
    will_call(model, "look")
    model.will(TextDelta("It did not work."), Done("stop"))
    reply = await chat.say("Go")
    assert (reply["status"], reply["parts"][0]["status"]) == ("complete", "error")
    assert "cut off" in reply["parts"][0]["output"]


async def test_a_result_that_is_larger_than_a_small_model_is_cut_to_fit(chat, model, offer, runtime):
    async with runtime.db.write() as session:
        await session.execute(update(Connection).values(models=[{"id": "small", "name": "Small", "context": 8_000}]))
    offer(tool("read", "word " * 12_000))
    offer(tool("date", "It is Thursday."))
    will_call(model, "read", "date")
    assert (await chat.say("Go"))["status"] == "complete"
    assert sum(tokens.of_turn(turn) for turn in model.requests[1].turns) < 6_000
    long, short = [outcome.blocks[0].text for outcome in model.requests[1].turns[-1].steps[-1].outcomes]
    assert long.startswith("word word") and long.endswith(context.CUT)
    assert short == "It is Thursday."


async def test_pictures_from_a_tool_are_shown_to_the_model_and_the_person(chat, model, offer, runtime):
    circle = await files.add(runtime, "local", "circle.png", PNG)
    offer(tool("draw", ToolResult("a circle", images=[Image(PNG, "image/png")], files=[circle])))
    will_call(model, "draw")
    part = (await chat.say("Go"))["parts"][0]
    assert [(file["file_id"], file["name"], file["kind"]) for file in part["files"]] == [
        (str(circle.id), "circle.png", "image")
    ]
    seen = [Text("a circle"), Image(PNG, "image/png")]
    assert model.requests[1].turns[-1].steps[0].outcomes[0].blocks == seen
    await chat.say("And later?")
    later = model.requests[2].turns[1].steps[0].outcomes[0].blocks
    assert later == seen, "else the provider would have to read the whole chat anew"


async def test_a_tool_that_needs_a_yes_waits_for_it(chat, model, offer, runtime):
    ran = []
    offer(tool("send", "sent", ran, rule="ask"))
    will_call(model, "send")
    run = await chat.start("Send it")
    await until(lambda: run.waiting)
    assert ran == [] and run.replies[0].parts[0]["status"] == "approval"
    await run.answer(run.replies[0].message.id, 0, "allow")
    await follow(run)
    assert ran == [{}]
    will_call(model, "send")
    second = await chat.start("Again")
    await until(lambda: second.waiting)
    await second.answer(second.replies[0].message.id, 0, "deny")
    reply = (await follow(second))[str(second.replies[0].message.id)]
    assert ran == [{}]
    assert reply["parts"][0]["status"] == "denied"
    assert model.requests[-1].turns[-1].steps[0].outcomes[0].blocks == [Text("The user declined this tool call.")]


async def nothing() -> None:
    pass


@pytest.mark.parametrize(("decision", "status"), [("allow", "done"), ("deny", "denied")])
async def test_a_tool_can_ask_about_a_call_that_its_rule_allows(chat, model, offer, decision, status):
    async def open_page(context, _input):
        await context.confirm("This address is new.")
        return ToolResult("A page")

    offer(replace(tool("open", allow_always=nothing), run=open_page))
    will_call(model, "open")
    run = await chat.start("Go")
    await until(lambda: run.waiting)
    part = run.replies[0].parts[0]
    assert (part["status"], part["why"]) == ("approval", "This address is new.")
    assert not part["can_allow_always"], "it is allowed always, that changes nothing"
    await run.answer(run.replies[0].message.id, 0, decision)
    await follow(run)
    assert run.replies[0].parts[0]["status"] == status


async def test_nobody_is_asked_twice_about_the_same_call(chat, model, offer):
    async def open_page(context, _input):
        await context.confirm("This address is new.")
        return ToolResult("A page")

    offer(replace(tool("open", rule="ask"), run=open_page))
    will_call(model, "open")
    run = await chat.start("Go")
    await until(lambda: run.waiting)
    assert run.replies[0].parts[0]["why"] == ""
    await run.answer(run.replies[0].message.id, 0, "allow")
    await follow(run)
    assert run.replies[0].parts[0]["status"] == "done"


async def test_a_yes_for_the_chat_is_remembered_in_this_chat_only(chat, model, offer, runtime, ref):
    offer(tool("send", "sent", rule="ask"))
    will_call(model, "send", "send")
    run = await chat.start("Send two")
    await until(lambda: run.waiting)
    await run.answer(run.replies[0].message.id, 0, "chat")
    await follow(run)
    will_call(model, "send")
    assert (await chat.say("And again"))["parts"][0]["status"] == "done"
    will_call(model, "send")
    other = await Chat(runtime, ref).start("Elsewhere")
    await until(lambda: other.waiting)
    other.stop()
    await follow(other)


async def test_always_is_saved_by_the_tool(chat, model, offer):
    saved = []

    async def save():
        saved.append(True)

    offer(tool("send", "sent", rule="ask", allow_always=save))
    will_call(model, "send")
    run = await chat.start("Send it")
    await until(lambda: run.waiting)
    assert run.replies[0].parts[0]["can_allow_always"]
    await run.answer(run.replies[0].message.id, 0, "always")
    await follow(run)
    assert saved == [True]


async def test_always_is_a_yes_for_the_running_reply_and_the_rule_decides_from_then_on(chat, model, offer, runtime):
    """The person can take the rule back in the settings. A yes that stayed with the chat would go on without them."""

    async def save():
        pass

    offer(tool("send", "sent", rule="ask", allow_always=save))
    will_call(model, "send", "send")
    will_call(model, "send")
    run = await chat.start("Send three")
    await until(lambda: run.waiting)
    await run.answer(run.replies[0].message.id, 0, "always")
    reply = (await follow(run))[str(run.replies[0].message.id)]
    assert [part["status"] for part in reply["parts"] if part["type"] == "tool"] == ["done"] * 3
    will_call(model, "send")
    later = await chat.start("And another")
    await until(lambda: later.waiting)
    later.stop()
    await follow(later)


async def test_always_where_that_is_not_possible_is_a_yes_for_this_call_only(chat, model, offer):
    offer(tool("send", "sent", rule="ask"))
    will_call(model, "send", "send")
    run = await chat.start("Send two")
    await until(lambda: len(run._questions) == 2)
    await run.answer(run.replies[0].message.id, 0, "always")
    await until(lambda: len(run._questions) == 1)
    run.stop()
    await follow(run)


async def test_calls_that_share_an_id_are_told_apart(chat, model, offer):
    ran = []
    offer(tool("send", "sent", ran, rule="ask"))
    started = ToolCallStarted("call_0", "send")
    model.will(started, started, *(ToolCallReady("call_0", "send", {"to": to}) for to in "ab"), Done("tools"))
    run = await chat.start("Send two")
    await until(lambda: len(run._questions) == 2)
    await run.answer(run.replies[0].message.id, 0, "deny")
    await run.answer(run.replies[0].message.id, 1, "allow")
    reply = (await follow(run))[str(run.replies[0].message.id)]
    assert [part["status"] for part in reply["parts"][:2]] == ["denied", "done"]
    assert ran == [{"to": "b"}]
    model.requests.clear()
    await chat.say("And?")
    ids = [call.id for call in model.requests[0].turns[1].steps[0].calls]
    assert len(set(ids)) == 2


async def test_an_id_from_an_earlier_step_does_not_take_the_new_call(chat, model, offer):
    offer(tool("look", "ok"))
    first, second = ToolCallStarted("call_0", "look"), ToolCallStarted("call_1", "look")
    model.will(first, ToolCallReady("call_0", "look", {}), second, Done("length"))  # cut off in the second call
    model.will(first, second, *(ToolCallReady(f"call_{n}", "look", {"n": n}) for n in (0, 1)), Done("tools"))
    run = await chat.start("Go")
    await run.runtime.runs.wait(run)
    calls = [part for part in (await chat.saved())[-1].parts if part["type"] == "tool"]
    assert [(part["step"], part["input"]) for part in calls] == [(0, {}), (1, {"n": 0}), (1, {"n": 1})]


async def test_an_answer_to_nothing_is_an_error(chat, model):
    model.will(asyncio.Event())
    run = await chat.start("Hi")
    with pytest.raises(Problem):
        await run.answer(run.replies[0].message.id, 0, "allow")
    run.stop()


async def test_stopping_while_a_tool_waits_or_runs_ends_the_tool_too(chat, model, offer):
    offer(tool("send", "sent", rule="ask"))
    will_call(model, "send")
    run = await chat.start("Send it")
    await until(lambda: run.waiting)
    run.stop()
    reply = (await follow(run))[str(run.replies[0].message.id)]
    assert reply["parts"][0]["status"] == "stopped"
    model.requests.clear()
    await chat.say("What happened?")
    outcome = model.requests[0].turns[1].steps[0].outcomes[0]
    assert outcome.failed and outcome.blocks == [Text("This call did not finish.")]


async def test_a_call_the_model_never_finished_writing_leaves_no_trace(chat, model, offer):
    offer(tool("send", "sent"))
    model.will(TextDelta("Sending."), ToolCallStarted("1", "send"), asyncio.Event())
    run = await chat.start("Send it")
    await until(lambda: len(run.replies[0].parts) == 2)
    run.stop()
    reply = (await follow(run))[str(run.replies[0].message.id)]
    assert [part["type"] for part in reply["parts"]] == ["text"]


async def test_the_providers_own_search_and_pictures_become_parts(chat, model, runtime):
    model.will(
        ProviderSearch("s", "podium"),
        ProviderSearch("s", "", done=True),
        ImageMade(b"png", "image/png"),
        Sources([Source("https://a.example"), Source("https://b.example")]),
        Sources([Source("https://b.example")]),
        Done("stop"),
    )
    parts = (await chat.say("Draw"))["parts"]
    assert parts[0] == {"type": "search", "id": "s", "query": "podium", "status": "done", "step": 0}
    assert (parts[1]["type"], parts[1]["kind"]) == ("file", "image")
    assert len(parts[2]["items"]) == 2
    async with runtime.db.read() as session:
        file = await session.get(File, uuid.UUID(parts[1]["file_id"]))
    assert await runtime.storage.get(file.storage_path) == b"png"
    assert file.conversation_id == chat.id


async def test_a_refused_field_is_remembered_for_next_time(chat, model, runtime, ref):
    model.will(Learned("temperature"), TextDelta("ok"), Done("stop"))
    await chat.say("Hi")

    async def quirks():
        async with runtime.db.read() as session:
            return (await session.get(Connection, ref.connection_id)).quirks

    async with asyncio.timeout(5):
        while await quirks() != {"small": ["temperature"]}:
            await asyncio.sleep(0.01)


async def test_a_reply_that_was_stopped_shows_what_it_cost(chat, model):
    model.will(Usage(input=1_000, output=1), TextDelta("Hello"), asyncio.Event())
    run = await chat.start("Hi")
    await until(lambda: run.replies[0].parts)
    run.stop()
    await follow(run)
    usage = (await chat.saved())[-1].usage
    assert (usage["input"], usage["context"], usage["cost"]) == (1_000, 1_001, pytest.approx(1_010 / 1e6))


async def test_the_speed_counts_only_what_was_written_in_that_time(chat, model, offer, monkeypatch):
    offer(tool("look", "ok"))
    clock = SimpleNamespace(now=5.0)
    monkeypatch.setattr("app.runs.reply.time", SimpleNamespace(perf_counter=lambda: clock.now))

    def a_tenth_of_a_second():
        clock.now += 0.1

    call = ToolCallReady("1", "look", {})
    model.will(ToolCallStarted("1", "look"), a_tenth_of_a_second, call, Usage(input=1, output=100), Done("tools"))
    # A thousand tokens of thinking that nobody was shown, before the first word.
    thought = Usage(input=1, output=1_100, reasoning=1_000)
    model.will(a_tenth_of_a_second, TextDelta("a"), a_tenth_of_a_second, TextDelta("b"), thought, Done("stop"))
    usage = (await chat.say("Go"))["usage"]
    assert (usage["output"], usage["tps"]) == (1_200, 1_000)
    assert (usage["ttft_ms"], usage["ms"]) == (200, 300)


# ---- the tree ----


async def test_editing_and_asking_again_add_versions_and_the_model_sees_only_its_own_branch(chat, model):
    await chat.say("first")
    first, answer = await chat.saved()
    await chat.say("edited", after=None)
    await chat.say(None, after=first.id)
    saved = await chat.saved()
    assert [message.parent_id for message in saved] == [None, first.id, None, saved[2].id, first.id]
    assert [len(request.turns) for request in model.requests] == [1, 1, 1]
    assert "first" in model.requests[2].turns[0].blocks[0].text
    assert "edited" in model.requests[1].turns[0].blocks[0].text


@pytest.fixture
def loaded(monkeypatch) -> list[uuid.UUID]:
    """The last message of each branch that was loaded."""
    asked_for, usual = [], chats.branch

    async def branch(session, chat_id, last):
        asked_for.append(last)
        return await usual(session, chat_id, last)

    monkeypatch.setattr(chats, "branch", branch)
    return asked_for


async def test_the_next_message_does_not_load_the_chat_again(chat, model, loaded):
    for number in range(3):
        model.will(TextDelta(f"answer {number}"), Done("stop"))
        await chat.say(f"question {number}")
    assert loaded == [None]
    told = str(model.requests[-1].turns)
    assert all(words in told for words in ("question 0", "answer 0", "question 1", "answer 1", "question 2"))


async def test_what_stays_in_memory_is_what_was_saved(chat, model, offer, runtime, loaded):
    offer(tool("look", "found it"))
    model.will(
        ReasoningDelta("Let me think"),
        ToolCallReady("c1", "look", {"q": "x"}),
        Usage(input=10, output=5),
        Done("tools", replay={"signed": [1, None, 0.5]}),
    )
    model.will(TextDelta("Here"), Sources([Source("https://a.example", "A")]), Done("stop"))
    await chat.say("Find it")
    model.will(ProviderError("overloaded", "Too busy."))
    await chat.say("And now?")
    run = await chat.start("Try again")
    assert loaded == [None]
    names = [column.key for column in Message.__table__.columns]
    async with runtime.db.read() as session:
        saved = await session.scalars(select(Message).where(Message.conversation_id == chat.id).order_by(Message.seq))
        for kept, stored in zip(run.path[:4], saved, strict=False):
            assert {name: getattr(kept, name) for name in names} == {name: getattr(stored, name) for name in names}


async def test_a_chat_that_was_deleted_does_not_go_on_from_memory(chat, model, runtime):
    await chat.say("Hi")
    async with runtime.db.write() as session:
        await session.execute(delete(Conversation).where(Conversation.id == chat.id))
    with pytest.raises(Problem, match="message"):
        await chat.start("Still there?")


async def test_only_the_chats_used_last_stay_in_memory(runtime, ref, model, loaded, monkeypatch):
    monkeypatch.setattr(manager, "KEPT", 2)
    first, second, third = (Chat(runtime, ref) for _ in range(3))
    for one in (first, second, first, third):
        await one.say("Hi")
    assert loaded == [None] * 3
    await first.say("And?")
    assert loaded == [None] * 3
    left = second.last
    await second.say("And?")
    assert loaded == [None] * 3 + [left]
    assert (await second.saved())[2].parent_id == left


async def test_one_question_to_two_models_makes_two_replies(chat, model):
    model.will(TextDelta("A"), Done("stop"))
    model.will(TextDelta("B"), Done("stop"))
    run = await chat.start("Compare", replies=2)
    messages = await follow(run)
    replies = [message for message in messages.values() if message["role"] == "assistant"]
    assert {reply["parts"][0]["text"] for reply in replies} == {"A", "B"}
    assert len({reply["parent_id"] for reply in replies}) == 1


async def test_replies_that_were_asked_for_together_have_the_same_time(chat, model):
    """That is how a browser knows, also much later, that they belong side by side."""
    await follow(await chat.start("Which is better?", replies=3))
    question, *replies = await chat.saved()
    assert len({reply.created_at for reply in replies}) == 1
    assert replies[0].created_at >= question.created_at


async def test_the_same_request_twice_is_one_run(chat, model, runtime):
    model.will(asyncio.Event())
    run = await chat.start("Hi")
    message, reply = run.path[-1], run.replies[0].message
    again = NewRun(
        chat_id=chat.id,
        message=NewMessage(id=message.id, parts=message.parts),
        replies=[NewReply(id=reply.id, model=chat.ref)],
    )
    assert await runtime.runs.start(ME, again) is run
    run.stop()
    await runtime.runs.wait(run)
    with pytest.raises(Problem) as refused:
        await runtime.runs.start(ME, again)
    assert refused.value.kind == "already_sent"


async def test_the_same_request_twice_at_the_same_moment_is_one_run(chat, model, runtime):
    order = NewRun(
        chat_id=chat.id,
        message=NewMessage(id=new_id(), parts=[{"type": "text", "text": "Hi"}]),
        replies=[NewReply(id=new_id(), model=chat.ref)],
    )
    first, second = await asyncio.gather(runtime.runs.start(ME, order), runtime.runs.start(ME, order))
    assert first is second
    await runtime.runs.wait(first)
    assert len(await chat.saved()) == 2


async def test_a_stranger_cannot_tell_that_a_chat_is_answering(chat, model, runtime):
    model.will(asyncio.Event())
    run = await chat.start("Hi")
    async with runtime.db.write() as session:
        theirs = Connection(user_id="stranger", name="A", preset="custom", protocol="openai-chat", base_url="http://m")
        session.add(theirs)
    chat.ref = ModelRef(connection_id=theirs.id, model_id="small")
    with pytest.raises(Problem) as refused:
        await chat.start("Hi", after=None, me=Identity("stranger"))
    assert refused.value.kind == "not_found"
    run.stop()


async def test_a_chat_that_is_answering_takes_no_second_message(chat, model):
    model.will(asyncio.Event())
    run = await chat.start("Hi")
    with pytest.raises(Problem) as refused:
        await chat.start("And?")
    assert refused.value.kind == "busy"
    run.stop()


async def test_other_peoples_chats_files_and_connections_do_not_exist(chat, runtime, ref):
    await chat.say("mine")
    stranger = Identity("someone-else")
    with pytest.raises(Problem, match="connection"):
        await chat.start("Hi", me=stranger)
    async with runtime.db.write() as session:
        file = File(user_id="someone-else", name="x.txt", storage_path="x")
        theirs = Project(user_id="someone-else", name="Theirs")
        session.add_all([file, theirs])
    with pytest.raises(Problem, match="file"):
        await chat.start("Hi", parts=[{"type": "file", "file_id": file.id}])
    with pytest.raises(Problem, match="project"):
        await Chat(runtime, ref, project_id=theirs.id).start("Hi")
    with pytest.raises(Problem, match="message"):
        await chat.start("Hi", after=new_id())


async def test_only_a_question_can_be_answered_again(chat):
    await chat.say("Hi")
    with pytest.raises(Problem, match="message of yours"):
        await chat.start(None, after=chat.last)


# ---- what the model is told ----


async def test_memories_are_still_known_when_the_message_they_came_with_is_left_out(chat, model, runtime):
    async with runtime.db.write() as session:
        session.add(Memory(user_id="local", category="fact", content="Has a dog named Miso"))
        await session.execute(update(Connection).values(models=[{"id": "small", "name": "Small", "context": 4_000}]))
    for number in range(5):
        model.will(TextDelta("well " * 700), Done("stop"))
        await chat.say(f"{number} " * 300)
    seen = model.requests[-1].turns
    assert len(seen) < 9
    assert "Miso" in seen[0].blocks[0].text and texts(model.requests[-1]).count("Miso") == 1


def texts(request) -> str:
    return "\n".join(
        block.text
        for turn in request.turns
        if isinstance(turn, UserTurn)
        for block in turn.blocks
        if hasattr(block, "text")
    )


async def test_the_date_and_memories_come_with_the_first_message_and_only_when_they_change(chat, model, runtime):
    async with runtime.db.write() as session:
        session.add(Memory(user_id="local", category="fact", content="Has a dog named Miso"))
    await chat.say("Hi")
    await chat.say("And?")
    assert texts(model.requests[0]).count("Miso") == 1
    assert texts(model.requests[1]).count("Miso") == 1
    assert model.requests[0].system == model.requests[1].system
    async with runtime.db.write() as session:
        await session.execute(update(Memory).values(is_active=False))
    await chat.say("Now?")
    assert "Miso" not in model.requests[2].turns[-1].blocks[0].text
    assert "Today is" in model.requests[2].turns[-1].blocks[0].text


@pytest.mark.parametrize("why", ["turned off", "temporary"])
async def test_memories_stay_out_when_not_wanted(runtime, ref, model, why):
    async with runtime.db.write() as session:
        session.add(Memory(user_id="local", category="fact", content="Has a dog named Miso"))
    chat = Chat(runtime, ref, temporary=why == "temporary")
    await chat.say("Hi", memory=why != "turned off")
    assert "Miso" not in texts(model.requests[0])


async def test_instructions_projects_quotes_and_skills_reach_the_model(runtime, ref, model):
    async with runtime.db.write() as session:
        about = {"about": "A baker", "instructions": "Be brief", "name_chats": "first_words"}
        await session.execute(update(User).values(settings=about))
        project = Project(user_id="local", name="Bread", instructions="Use grams")
        session.add(project)
        session.add(Skill(user_id="local", name="proof", description="Proofing", body="Wait two hours"))
    chat = Chat(runtime, ref, project_id=project.id)
    parts = [{"type": "skill", "name": "proof"}, {"type": "quote", "text": "a\nb"}, {"type": "text", "text": "Why?"}]
    await chat.say(None, parts=parts)
    request = model.requests[0]
    for told in ("A baker", "Be brief", "Use grams"):
        assert told in request.system
    assert "Wait two hours" in texts(request)
    assert "> a\n> b\n\nWhy?" in texts(request)


async def test_only_the_model_that_made_a_reply_gets_its_replay(chat, model, runtime, ref):
    model.will(TextDelta("signed"), Done("stop", replay={"signature": "abc"}))
    await chat.say("Hi")
    await chat.say("And?")
    assert model.requests[1].turns[1] == ReplyTurn(steps=model.requests[1].turns[1].steps)
    assert model.requests[1].turns[1].steps[0].replay == {"signature": "abc"}
    chat.ref = ModelRef(connection_id=ref.connection_id, model_id="other")
    await chat.say("You?")
    assert model.requests[2].turns[1].steps[0].replay is None


async def test_a_reply_that_never_came_does_not_leave_a_gap(chat, model):
    model.will(ProviderError("network", "Offline."))
    await chat.say("one")
    await chat.say("two")
    assert len(model.requests[1].turns) == 1
    assert "one" in texts(model.requests[1]) and "two" in texts(model.requests[1])


# ---- names ----


async def with_model_names(runtime) -> None:
    async with runtime.db.write() as session:
        await session.execute(update(User).values(settings={"name_chats": "model"}))


async def title_of(runtime, chat) -> str:
    async with runtime.db.read() as session:
        return (await session.get(Conversation, chat.id)).title


async def test_a_file_that_came_before_the_first_message_does_not_decide_what_the_chat_is(runtime, ref, model):
    async with runtime.db.write() as session:
        project = Project(user_id="local", name="Bread")
        session.add(project)
    chat = Chat(runtime, ref, project_id=project.id, temporary=True)
    file = await files.add(runtime, "local", "notes.txt", b"Rye", chat_id=chat.id)
    await chat.say("What is in it?", parts=[{"type": "file", "file_id": str(file.id)}])
    async with runtime.db.read() as session:
        saved = await session.get(Conversation, chat.id)
        assert (saved.project_id, saved.temporary) == (project.id, True)
    assert "Rye" in model.requests[0].turns[0].blocks[0].text
    chat.new = NewChat()
    await chat.say("And now?")
    async with runtime.db.read() as session:
        assert (await session.get(Conversation, chat.id)).temporary, "only the first message says what a chat is"


async def test_a_file_that_came_into_a_chat_that_was_never_begun_moves_to_the_one_it_is_sent_in(runtime, ref, model):
    """Otherwise it would be cleared away together with the empty chat."""
    begun = Chat(runtime, ref)
    kept = await files.add(runtime, "local", "kept.txt", b"Rye", chat_id=begun.id)
    await begun.say("Hi")
    draft = await files.add(runtime, "local", "draft.txt", b"Oats", chat_id=new_id())
    library = await files.add(runtime, "local", "library.txt", b"Barley")
    chat = Chat(runtime, ref)
    await chat.say("All", parts=[{"type": "file", "file_id": str(file.id)} for file in (kept, draft, library)])
    async with runtime.db.read() as session:
        places = {file.name: file.conversation_id for file in await session.scalars(select(File))}
    assert places == {"kept.txt": begun.id, "draft.txt": chat.id, "library.txt": None}


async def test_what_replies_used_is_added_up_and_stays_when_the_chat_goes(chat, model, runtime):
    model.will(TextDelta("One"), Usage(input=1_000, output=100), Done("stop"))
    await chat.say("First")
    model.will(TextDelta("Two"), Usage(input=2_000, output=200, cached=1_000), Done("stop"))
    await chat.say("Second")
    model.will(ProviderError("rate_limit", "Slow down."))
    await chat.say("Third")
    async with runtime.db.write() as session:
        await session.execute(delete(Conversation))
    async with runtime.db.read() as session:
        [row] = await usage.totals(session, "local")
    assert (row.model, row.connection, row.replies, row.input, row.output) == ("Small", "Scripted", 2, 3_000, 300)
    assert (row.cached, row.unpriced, round(row.cost, 6)) == (1_000, 0, 0.0051)


async def test_a_reply_and_the_name_it_gives_count_for_the_day_it_is_where_the_person_is(chat, model, runtime):
    await with_model_names(runtime)
    zones = ["Pacific/Kiritimati", "Pacific/Pago_Pago"]  # 25 hours apart, so these are always two days
    days = {datetime.now(ZoneInfo(zone)).date() for zone in zones}
    model.will(TextDelta("One."), Usage(input=5), Done("stop"))
    model.will(TextDelta("A name"), Usage(input=5), Done("stop"))
    model.will(TextDelta("Two."), Usage(input=5), Done("stop"))
    for zone in zones:
        await chat.say("Go", time_zone=zone)
    async with runtime.db.read() as session:
        assert set(await session.scalars(select(UsageDay.day))) == days
        assert await session.scalar(select(func.sum(UsageDay.input))) == 15


@pytest.mark.parametrize(
    ("preset", "engine", "searches"),
    [("openai", "auto", True), ("xai", "auto", False), ("xai", "provider", True), ("openai", "duckduckgo", False)],
)
async def test_the_provider_searches_only_where_that_leaves_the_other_tools(
    chat, model, runtime, preset, engine, searches
):
    async with runtime.db.write() as session:
        await session.execute(
            update(Connection).values(preset=preset, models=[{"id": "small", "context": 32_000, "web_search": True}])
        )
        await session.execute(update(User).values(settings={"name_chats": "first_words", "search_engine": engine}))
    await chat.say("What is new?", web=True)
    request = model.requests[0]
    assert request.web_search is searches
    assert ("web_search" in {tool.name for tool in request.tools}) is not searches
    assert "save_memory" in {tool.name for tool in request.tools}


async def test_a_chat_is_named_by_its_first_words_and_then_by_the_model(chat, model, runtime):
    await with_model_names(runtime)
    go = asyncio.Event()
    model.will(TextDelta("Sure."), Done("stop"))
    model.will(go, TextDelta('"Sourdough for beginners."\nHope that helps'), Done("stop"))
    run = await chat.start("How do I make sourdough bread at home?")
    assert await title_of(runtime, chat) == "How do I make sourdough bread at home?"
    go.set()
    frames = await frames_of(run)
    assert {"type": "title", "chat_id": str(chat.id), "title": "Sourdough for beginners"} in frames
    assert await title_of(runtime, chat) == "Sourdough for beginners"
    await chat.say("Thanks")
    assert len(model.requests) == 3, "a chat is named once"


async def test_a_name_the_person_chose_is_never_replaced(chat, model, runtime):
    await with_model_names(runtime)
    go = asyncio.Event()
    model.will(TextDelta("Sure."), Done("stop"))
    model.will(go, TextDelta("Something else"), Done("stop"))
    run = await chat.start("Hi")
    await until(lambda: len(model.requests) == 2)
    async with runtime.db.write() as session:
        await session.execute(update(Conversation).values(title="Mine", named_by_user=True))
    go.set()
    await follow(run)
    assert await title_of(runtime, chat) == "Mine"


async def test_the_next_message_does_not_wait_for_a_name(chat, model, runtime):
    await with_model_names(runtime)
    model.will(TextDelta("Sure."), Done("stop"))
    model.will(asyncio.Event())
    first = await chat.start("Hi")
    await until(lambda: len(model.requests) == 2)
    model.will(TextDelta("Second"), Done("stop"))
    model.will(TextDelta("A name"), Done("stop"))
    await chat.say("And?")
    await follow(first)
    assert await title_of(runtime, chat) == "A name"


async def test_a_failed_name_keeps_the_first_words(chat, model, runtime):
    await with_model_names(runtime)
    model.will(TextDelta("Sure."), Done("stop"))
    model.will(ProviderError("rate_limit", "Slow down."))
    await chat.say("Hello you")
    assert await title_of(runtime, chat) == "Hello you"


async def until(condition) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.001)
