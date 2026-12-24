"""Claude over the Messages API: what goes out, what comes back, and when its thinking may go back with it."""

import asyncio
import base64
import hashlib
import json
import threading

import httpx2
import pytest

from app.providers.anthropic import Adapter
from app.providers.base import (
    Done,
    Drawing,
    Image,
    Learned,
    ModelInfo,
    Pdf,
    ProviderError,
    ProviderSearch,
    Reasoning,
    ReasoningDelta,
    Recording,
    ReplyTurn,
    Request,
    Source,
    Sources,
    Step,
    Target,
    Text,
    TextDelta,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    ToolOutcome,
    ToolSpec,
    Usage,
    UserTurn,
)
from tests.providers.wire import KEY, NOTHING, Answer, calls_of, collect, event, reasoning_of, reply, sse, text_of

LEVELS = ["low", "medium", "high", "xhigh", "max"]
OPUS = ModelInfo(id="claude-opus-5-6", max_output=128_000, images=True, pdfs=True, reasoning=Reasoning(efforts=LEVELS))
HAIKU = ModelInfo(id="claude-haiku-4-5", max_output=64_000, reasoning=Reasoning(default="none", can_turn_off=True))
WEATHER = ToolSpec("get_weather", "Current weather for a city", {"type": "object", "properties": {"city": {}}})
CLOCK = ToolSpec("get_time", "The time of day", {"type": "object"})
PNG = Image(b"\x89PNG", "image/png")

# ---- streams, as Anthropic sends them ----

PING = event(b'{"type": "ping"}', "ping")
STOP = {"type": "message_stop"}


def stream(*frames, **more) -> Answer:
    """Every event carries its type as its name, too."""
    return sse(*[event(frame, frame["type"]) if isinstance(frame, dict) else frame for frame in frames], **more)


def start(**usage) -> dict:
    message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "content": []}
    usage = usage or {"input_tokens": 9, "output_tokens": 1}
    return {"type": "message_start", "message": message | {"stop_reason": None, "stop_sequence": None, "usage": usage}}


def block(index: int, *deltas: dict, **content) -> list[dict]:
    """A whole block: its beginning, the deltas and its end."""
    return [
        {"type": "content_block_start", "index": index, "content_block": content},
        *[{"type": "content_block_delta", "index": index, "delta": delta} for delta in deltas],
        {"type": "content_block_stop", "index": index},
    ]


def text(index: int, *pieces: str) -> list[dict]:
    return block(index, *[{"type": "text_delta", "text": piece} for piece in pieces], type="text", text="")


def thinking(index: int, words: str, signature: str) -> list[dict]:
    deltas = [{"type": "thinking_delta", "thinking": words}] if words else []
    signed = {"type": "signature_delta", "signature": signature}
    return block(index, *deltas, signed, type="thinking", thinking="", signature="")


def call(index: int, call_id: str, name: str, *pieces: str, kind: str = "tool_use") -> list[dict]:
    deltas = [{"type": "input_json_delta", "partial_json": piece} for piece in pieces]
    return block(index, *deltas, type=kind, id=call_id, name=name, input={})


def end(reason: str, details: dict | None = None, **usage) -> dict:
    delta = {"stop_reason": reason, "stop_sequence": None} | ({"stop_details": details} if details else {})
    return {"type": "message_delta", "delta": delta, "usage": usage or {"output_tokens": 2}}


ASKED = Usage(input=9)  # what `start` tells about the question, before there is an answer

# The cases A01 to A08 of the research notes.
A01 = [
    start(input_tokens=377, cache_creation_input_tokens=0, cache_read_input_tokens=100, output_tokens=1),
    *thinking(0, "Plan.", "EqQB")[:1],
    PING,
    *thinking(0, "Plan.", "EqQB")[1:],
    *text(1, "Let me check."),
    *call(2, "toolu_1", "get_weather", "", '{"city":"Pa', 'ris"}'),
    *call(3, "toolu_2", "get_time"),
    end("tool_use", output_tokens=65),
    STOP,
]
A02 = [
    start(),
    *thinking(0, "", "EqQB"),
    *block(1, type="redacted_thinking", data="ZZZZ"),
    *text(2, "Hi"),
    end("end_turn", output_tokens=12),
    STOP,
]
OVERLOADED = event(b'{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}', "error")
A03 = [start(), *text(0, "Hel")[:-1], OVERLOADED]
A04 = [
    {"type": "brand_new_event", "x": 1},
    {"type": "content_block_stop", "index": 7},
    start(),
    *block(0, {"type": "brand_new_delta", "y": 2}, {"type": "text_delta", "text": "Hi"}, type="text", text=""),
    end("end_turn"),
    STOP,
    PING,
]
WHY = {"type": "refusal", "category": "cyber", "explanation": "This request was refused due to policy."}
A05 = [start(), *text(0), end("refusal", WHY, output_tokens=0), STOP]
A06 = [
    start(),
    *call(0, "toolu_1", "write_file", '{"text":"half a sen')[:-1],
    end("max_tokens", output_tokens=100),
    STOP,
]
A07 = [
    start(),
    *call(0, "srvtoolu_1", "web_search", '{"query":"x"}', kind="server_tool_use"),
    end("pause_turn", output_tokens=20),
    STOP,
]
FORGED = (
    "messages.1.content.0: Invalid `signature` in `thinking` block. The block is bound to a different conversation. "
    'Remove the block, or set `thinking.block_binding.prefix_mismatch_behavior` to "drop_block".'
)
UNREADABLE = (
    "messages.1.content.0: `thinking` or `redacted_thinking` blocks in the latest assistant message cannot be modified."
)


def refused(message: str, kind: str = "invalid_request_error", status: int = 400, **more) -> Answer:
    error = {"type": kind, "message": message} | more
    return reply({"type": "error", "error": error, "request_id": "req_1"}, status)


# ---- asking ----


def user(*blocks) -> UserTurn:
    return UserTurn([Text(block) if isinstance(block, str) else block for block in blocks])


def asking(*turns, **changes) -> Request:
    known = {"model": OPUS, "system": "Be brief.", "turns": list(turns) or [user("Hello")], "cache_key": "chat"}
    return Request(**known | changes)


async def ask(server, http, request: Request | None = None, **target) -> list:
    return await collect(Adapter().stream(http, server.target(**target), request or asking()))


async def body_of(server, http, request: Request, **target) -> dict:
    """What the server gets to read."""
    server.will(stream(*A04))
    assert text_of(await ask(server, http, request, **target)) == "Hi"
    return server.received[-1].json


def answered(events: list, result: str = "18 C") -> ReplyTurn:
    """The answer as the chat remembers it. Postgres sorts the keys of what it stores."""
    calls = [ToolCall(call.id, call.name, call.input) for call in calls_of(events)]
    outcomes = [ToolOutcome(call.id, call.name, [Text(result)]) for call in calls]
    stored = json.loads(json.dumps(events[-1].replay, sort_keys=True))
    return ReplyTurn([Step(text_of(events), calls, outcomes, stored)])


def going_on(*replies: ReplyTurn) -> ReplyTurn:
    """Several answers of one reply."""
    return ReplyTurn([step for reply in replies for step in reply.steps])


def blocks_of(body: dict, role: str = "assistant") -> list[dict]:
    return [block for message in body["messages"] if message["role"] == role for block in message["content"]]


def signatures_in(body: dict) -> list[str]:
    return [block["signature"] for block in blocks_of(body) if block["type"] == "thinking"]


# ---- what comes back ----


async def test_thinking_text_and_two_calls_arrive_in_order(server, http, every_way):
    server.will(stream(*A01))
    *events, done = await ask(server, http)
    assert events == [
        Usage(input=477, cached=100),
        ReasoningDelta("Plan.", 0),
        TextDelta("Let me check."),
        ToolCallStarted("toolu_1", "get_weather"),
        ToolCallStarted("toolu_2", "get_time"),
        ToolCallReady("toolu_1", "get_weather", {"city": "Paris"}),
        ToolCallReady("toolu_2", "get_time", {}),
        Usage(input=477, output=65, cached=100),
    ]
    assert done.reason == "tools"


async def test_hidden_thinking_shows_nothing_and_goes_back_as_it_came(server, http, every_way):
    server.will(stream(*A02))
    events = await ask(server, http)
    assert events[:-1] == [ASKED, TextDelta("Hi"), Usage(input=9, output=12)]
    body = await body_of(server, http, asking(user("Hello"), answered(events), user("More")))
    assert blocks_of(body) == [
        {"type": "thinking", "thinking": "", "signature": "EqQB"},
        {"type": "redacted_thinking", "data": "ZZZZ"},
        {"type": "text", "text": "Hi"},
    ]


async def test_an_error_in_the_middle_keeps_the_text_before_it(server, http, every_way):
    server.will(stream(*A03))
    *events, error = await ask(server, http)
    assert text_of(events) == "Hel"
    assert (error.kind, error.detail) == ("overloaded", "Overloaded")


async def test_events_nobody_knows_do_no_harm(server, http, every_way):
    server.will(stream(*A04))
    events = await ask(server, http)
    assert events[:-1] == [ASKED, TextDelta("Hi"), Usage(input=9, output=2)]
    assert events[-1].reason == "stop"


async def test_a_refusal_is_no_answer_and_leaves_nothing_to_send_back(server, http, every_way):
    server.will(stream(*A05))
    events = await ask(server, http)
    assert events == [ASKED, Usage(input=9, output=0), Done("refusal", None)]


async def test_a_call_that_was_cut_off_never_runs(server, http, every_way):
    server.will(stream(*A06))
    events = await ask(server, http)
    assert calls_of(events) == []
    assert events[-1].reason == "length"


async def test_a_finished_call_does_not_run_either_when_the_next_one_was_cut_off(server, http):
    server.will(
        stream(
            start(),
            *text(0, "Two files."),
            *call(1, "a", "f", "{}"),
            *call(2, "b", "f", "{")[:-1],
            end("max_tokens"),
            STOP,
        )
    )
    events = await ask(server, http)
    assert calls_of(events) == [] and events[-1].reason == "length"
    body = await body_of(server, http, asking(user("Hello"), answered(events), user("Go on")))
    assert blocks_of(body) == [{"type": "text", "text": "Two files."}]


async def test_a_pause_goes_back_untouched_with_nothing_after_it(server, http, every_way):
    server.will(stream(*A07))
    events = await ask(server, http, asking(web_search=True))
    assert events[:-1] == [ASKED, ProviderSearch("srvtoolu_1", "x"), Usage(input=9, output=20)]
    assert events[-1].reason == "pause"
    body = await body_of(server, http, asking(user("Hello"), answered(events), web_search=True))
    search = {"type": "server_tool_use", "id": "srvtoolu_1", "name": "web_search", "input": {"query": "x"}}
    assert body["messages"][-1] == {"role": "assistant", "content": [search]}


@pytest.mark.parametrize("message", [FORGED, UNREADABLE])
async def test_a_refused_signature_costs_one_more_request_and_the_thinking(server, http, every_way, message):
    server.will(stream(*A02))
    before = answered(await ask(server, http))
    server.will(refused(message), stream(*thinking_answer("Hi", "New")))
    turns = [user("Hello"), before, user("More")]
    events = await ask(server, http, asking(*turns))
    assert text_of(events) == "Hi" and events[-1].reason == "stop"
    _, first, second = server.received
    assert [block["type"] for block in blocks_of(first.json)] == ["thinking", "redacted_thinking", "text"]
    assert [block["type"] for block in blocks_of(second.json)] == ["text"]

    body = await body_of(server, http, asking(*turns, answered(events), user("And more")))
    assert signatures_in(body) == ["New"], "the refused thinking stays out, what came after it does not"


def thinking_answer(words: str, signature: str) -> list[dict]:
    return [start(), *thinking(0, "Hm.", signature), *text(1, words), end("end_turn"), STOP]


async def test_a_signature_that_is_refused_twice_is_an_error(server, http):
    server.will(stream(*A02))
    before = answered(await ask(server, http))
    server.will(refused(FORGED), refused(FORGED))
    (error,) = await ask(server, http, asking(user("Hello"), before, user("More")))
    assert error.kind == "invalid_request" and len(server.received) == 3


async def test_arguments_that_are_no_json_are_handed_over_as_they_are(server, http, every_way):
    broken = '{"location": "Paris", "unit": celsius}'
    server.will(stream(start(), *call(0, "toolu_1", "get_weather", broken[:20], broken[20:]), end("tool_use"), STOP))
    events = await ask(server, http)
    assert calls_of(events) == [ToolCallReady("toolu_1", "get_weather", {}, broken)]
    body = await body_of(server, http, asking(user("Hello"), answered(events), tools=[WEATHER]))
    assert blocks_of(body)[0]["input"] == {}, "the server only accepts an object"


async def test_a_list_is_no_set_of_arguments(server, http):
    server.will(stream(start(), *call(0, "toolu_1", "get_weather", "[1]"), end("tool_use"), STOP))
    assert calls_of(await ask(server, http)) == [ToolCallReady("toolu_1", "get_weather", {}, "[1]")]


async def test_later_counts_replace_earlier_ones_and_cached_tokens_are_part_of_the_input(server, http, every_way):
    first = start(input_tokens=25, cache_creation_input_tokens=10, cache_read_input_tokens=5, output_tokens=1)
    details = {"output_tokens_details": {"thinking_tokens": 3}, "server_tool_use": {"web_search_requests": 1}}
    last = end("end_turn", input_tokens=40, cache_creation_input_tokens=12, output_tokens=8, **details)
    last["usage"]["cache_read_input_tokens"] = None
    server.will(stream(first, *text(0, "Hello there!"), last, STOP))
    events = await ask(server, http)
    assert events[-2] == Usage(input=57, output=8, cached=5, cache_write=12, reasoning=3)


@pytest.mark.parametrize(
    ("reason", "kind"),
    [("model_context_window_exceeded", "context_too_long"), ("schema_enforcement_failed", "bad_response")],
)
async def test_an_ending_that_spoils_the_answer_is_an_error(server, http, reason, kind):
    server.will(stream(start(), *text(0, "Half"), *call(1, "toolu_1", "get_time"), end(reason), STOP))
    *events, error = await ask(server, http)
    assert text_of(events) == "Half" and calls_of(events) == []
    assert isinstance(error, ProviderError) and error.kind == kind
    assert events[-1] == Usage(input=9, output=2), "it is paid for all the same"


async def test_a_question_is_counted_also_when_its_answer_is_stopped(server, http):
    begun = start(input_tokens=5, cache_read_input_tokens=90_000, output_tokens=1)
    server.will(stream(begun, *text(0, "Hi")[:-1], server.left))
    seen = []
    async for item in Adapter().stream(http, server.target(), asking()):
        seen.append(item)
        if isinstance(item, TextDelta):
            break
    assert seen == [Usage(input=90_005, cached=90_000), TextDelta("Hi")]


# ---- connections that end too early ----


@pytest.mark.parametrize("how", ["clean", "cut", "reset"])
async def test_a_stream_without_its_end_is_interrupted_and_runs_no_tool(server, http, every_way, how):
    server.will(stream(*A01[:-2], b'event: message_delta\ndata: {"type":"message_de', end=how))
    *events, error = await ask(server, http)
    assert text_of(events) == "Let me check." and calls_of(events) == []
    assert error.kind == "interrupted" and "Testhost" in error.message


async def test_a_stream_with_nothing_in_it_says_so(server, http):
    server.will(stream())
    (error,) = await ask(server, http)
    assert error.kind == "interrupted" and "nothing" in error.message


async def test_a_reason_to_stop_is_enough_when_the_last_event_never_comes(server, http):
    server.will(stream(*A02[:-1]))
    assert (await ask(server, http))[-1].reason == "stop"


async def test_a_connection_dropped_before_the_first_byte_is_tried_again(server, http):
    server.will(NOTHING, stream(*A04))
    assert text_of(await ask(server, http)) == "Hi"


async def test_stopping_hangs_up(server, http):
    server.will(stream(start(), *text(0, "Hel")[:-1], server.left))
    events = Adapter().stream(http, server.target(), asking())
    assert [await anext(events), await anext(events)] == [ASKED, TextDelta("Hel")]
    await events.aclose()
    async with asyncio.timeout(5):
        await server.left.wait()


async def test_an_answer_in_one_piece_is_an_answer_too(server, http):
    content = [
        {"type": "thinking", "thinking": "Plan.", "signature": "EqQB"},
        {"type": "text", "text": "Let me check."},
        {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Paris"}},
    ]
    usage = {"input_tokens": 3, "output_tokens": 1}
    server.will(reply({"type": "message", "content": content, "stop_reason": "tool_use", "usage": usage}))
    events = await ask(server, http)
    assert reasoning_of(events) == "Plan." and text_of(events) == "Let me check."
    assert calls_of(events) == [ToolCallReady("toolu_1", "get_weather", {"city": "Paris"})]
    assert events[-2] == Usage(input=3, output=1)


# ---- the request ----


async def test_a_request_holds_what_anthropic_needs_and_nothing_to_be_safe(server, http):
    body = await body_of(server, http, asking(user("Hello"), model=ModelInfo(id="m"), cache_key=""))
    assert body == {
        "model": "m",
        "max_tokens": 16_000,
        "stream": True,
        "system": [{"type": "text", "text": "Be brief."}],
        "messages": [{"role": "user", "content": [{"type": "text", "text": "Hello"}]}],
    }
    sent = server.request
    assert (sent.method, sent.path) == ("POST", "/v1/messages")
    assert sent.headers["x-api-key"] == KEY and "authorization" not in sent.headers
    assert sent.headers["anthropic-version"] == "2023-06-01"


@pytest.mark.parametrize("base", ["", "/", "/v1", "/v1/", "/anthropic", "/anthropic/v1"])
async def test_the_address_works_with_and_without_its_version(server, http, base):
    await body_of(server, http, asking(), base=base)
    assert server.request.path == ("/anthropic" if "anthropic" in base else "") + "/v1/messages"


async def test_headers_of_the_person_win_and_no_key_is_no_header(server, http):
    await body_of(
        server, http, asking(), key="", headers={"Anthropic-Version": "2024-01-01", "Authorization": "Bearer x"}
    )
    headers = server.request.headers
    assert headers["anthropic-version"] == "2024-01-01" and headers["authorization"] == "Bearer x"
    assert "x-api-key" not in headers


async def official(request: Request) -> httpx2.Request:
    """The request that would go to Anthropic itself."""
    sent = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        whole = stream(*A04)
        return httpx2.Response(200, headers=whole.headers, content=b"".join(whole.body))

    target = Target("c1", "Anthropic", "anthropic", "anthropic", "https://api.anthropic.com", KEY)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as http:
        assert text_of(await collect(Adapter().stream(http, target, request))) == "Hi"
    return sent[0]


async def test_anthropic_itself_gets_the_newest_version_and_no_sampling():
    sent = await official(asking(params={"temperature": 0.5, "top_p": 0.9, "top_k": 4, "service_tier": "auto"}))
    assert str(sent.url) == "https://api.anthropic.com/v1/messages"
    assert sent.headers["anthropic-version"] == "2026-10-21"
    body = json.loads(sent.content)
    assert not {"temperature", "top_p", "top_k"} & body.keys()
    assert body["service_tier"] == "auto"


async def test_another_server_gets_what_the_person_set(server, http):
    body = await body_of(server, http, asking(params={"temperature": 0.5, "max_tokens": 700, "stream": False}))
    assert (body["temperature"], body["max_tokens"], body["stream"]) == (0.5, 700, True)


@pytest.mark.parametrize(
    ("asked", "limit", "sent"),
    [(None, None, 16_000), (None, 128_000, 128_000), (500, 128_000, 500), (9_000, 8_000, 8_000)],
)
async def test_the_length_limit_is_the_smaller_of_what_is_wanted_and_possible(server, http, asked, limit, sent):
    model = ModelInfo(id="m", max_output=limit)
    assert (await body_of(server, http, asking(model=model, max_output=asked)))["max_tokens"] == sent


async def test_a_chat_is_cached_and_a_single_question_is_not(server, http):
    chat = await body_of(server, http, asking())
    once = await body_of(server, http, asking(cache_key=""))
    assert chat["cache_control"] == chat["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in json.dumps(once)


async def test_pictures_and_pdfs_go_out_as_bare_base64(server, http):
    body = await body_of(server, http, asking(user(PNG, Pdf(b"%PDF", "report.pdf", "Words"), "What is this?")))
    assert blocks_of(body, "user") == [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw=="}},
        {
            "type": "document",
            "title": "report.pdf",
            "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(b"%PDF").decode()},
        },
        {"type": "text", "text": "What is this?"},
    ]


async def test_a_picture_that_anthropic_would_refuse_is_not_sent(server, http, monkeypatch):
    """A tool can make one, and it stays in the chat. Every later question would be refused because of it."""
    monkeypatch.setattr("app.providers.anthropic.PICTURE_BYTES", 4)
    large = Image(b"\x89PNG and more", "image/png")
    large_one, small_one, _ = blocks_of(await body_of(server, http, asking(user(large, PNG, "Look"))), "user")
    assert (large_one["type"], small_one["type"]) == ("text", "image")
    assert "too large" in large_one["text"]


async def test_a_large_file_does_not_hold_up_the_other_chats(server, http, monkeypatch):
    begun, others_went_on = threading.Event(), threading.Event()

    def slow(_data: bytes) -> bytes:
        begun.set()
        assert others_went_on.wait(5)
        return b"AAAA"

    monkeypatch.setattr("app.providers.anthropic.base64.b64encode", slow)
    asked = asyncio.create_task(body_of(server, http, asking(user(PNG, "Look"))))
    while not begun.is_set():
        await asyncio.sleep(0.001)
    others_went_on.set()
    await asked


async def test_a_model_that_cannot_see_gets_words_instead(server, http):
    blind = ModelInfo(id="m", images=False)
    body = await body_of(server, http, asking(user(PNG, Pdf(b"%PDF", "report.pdf", "Words"), "Hi"), model=blind))
    picture, pdf, words = (block["text"] for block in blocks_of(body, "user"))
    assert "picture" in picture and "report.pdf" in pdf and "Words" in pdf and words == "Hi"


async def test_empty_text_is_never_sent_because_it_is_refused(server, http):
    empty = ReplyTurn([Step("\n")])
    body = await body_of(server, http, asking(user("Hello"), empty, user("", "Still there?")))
    assert body["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "Hello"}, {"type": "text", "text": "Still there?"}]}
    ]


async def test_answers_of_other_models_go_out_as_text_and_calls(server, http):
    calls = [ToolCall("call_1", "get_weather", {"city": "Paris"}), ToolCall("call_2", "get_time", {})]
    outcomes = [
        ToolOutcome("call_1", "get_weather", [Text("18 C"), PNG]),
        ToolOutcome("call_2", "get_time", [Text("The clock is broken.")], failed=True),
    ]
    turn = ReplyTurn([Step("Let me check.", calls, outcomes), Step("It is 18 C.")])
    body = await body_of(server, http, asking(user("Weather?"), turn, user("Thanks"), tools=[WEATHER, CLOCK]))
    picture = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw=="}}
    assert body["messages"][1:] == [
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Let me check."},
                {"type": "tool_use", "id": "call_1", "name": "get_weather", "input": {"city": "Paris"}},
                {"type": "tool_use", "id": "call_2", "name": "get_time", "input": {}},
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "call_1",
                    "content": [{"type": "text", "text": "18 C"}, picture],
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "call_2",
                    "content": [{"type": "text", "text": "The clock is broken."}],
                    "is_error": True,
                },
            ],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "It is 18 C."}]},
        {"role": "user", "content": [{"type": "text", "text": "Thanks"}]},
    ]


async def test_a_tool_that_said_nothing_still_has_a_result(server, http):
    turn = ReplyTurn(
        [Step("", [ToolCall("c", "get_time", {})], [ToolOutcome("c", "get_time", [Text("")], failed=True)])]
    )
    body = await body_of(server, http, asking(user("Time?"), turn, tools=[CLOCK]))
    (result,) = body["messages"][-1]["content"]
    assert result["content"][0]["text"].strip()


async def test_tools_are_sorted_so_that_their_order_never_matters(server, http):
    one = await body_of(server, http, asking(tools=[WEATHER, CLOCK]))
    other = await body_of(server, http, asking(tools=[CLOCK, WEATHER]))
    assert (
        one["tools"]
        == other["tools"]
        == [
            {"name": "get_time", "description": "The time of day", "input_schema": {"type": "object"}},
            {"name": "get_weather", "description": WEATHER.description, "input_schema": WEATHER.schema},
        ]
    )
    assert "tool_choice" not in one


@pytest.mark.parametrize("word", ["oneOf", "anyOf", "allOf"])
async def test_a_tool_that_takes_several_forms_shows_the_names_of_all_of_them(server, http, word):
    """Anthropic refuses the whole request when a schema begins with one of these words."""
    by_id = {"properties": {"id": {"type": "integer"}}, "required": ["id"]}
    by_name = {"$ref": "#/$defs/name"}
    schema = {"type": "object", "$defs": {"name": {"properties": {"name": {"type": "string"}}}}, word: [by_id, by_name]}
    body = await body_of(server, http, asking(tools=[ToolSpec("find", "", schema)]))
    (sent,) = body["tools"]
    assert sent["input_schema"]["type"] == "object" and word not in sent["input_schema"]
    assert sent["input_schema"]["properties"] == {"id": {"type": "integer"}, "name": {"type": "string"}}


async def test_every_other_schema_goes_out_as_it_is(server, http):
    either = {"anyOf": [{"type": "string"}, {"$ref": "#/$defs/n"}]}
    schema = {"type": "object", "$defs": {"n": {"type": "integer"}}, "properties": {"id": either}}
    schema |= {"additionalProperties": False, "required": ["id"]}
    body = await body_of(server, http, asking(tools=[ToolSpec("find", "", schema)]))
    assert body["tools"][0]["input_schema"] == schema


async def test_calls_from_before_need_their_tools_also_when_none_may_be_used_now(server, http):
    server.will(stream(*A01))
    turns = [user("Weather?"), answered(await ask(server, http, asking(tools=[WEATHER, CLOCK]))), user("Thanks")]
    body = await body_of(server, http, asking(*turns))
    assert [tool["name"] for tool in body["tools"]] == ["get_time", "get_weather"]
    assert body["tool_choice"] == {"type": "none"}


# ---- thinking on, off and how much ----

SONNET = ModelInfo(id="claude-sonnet-5-5", reasoning=Reasoning(efforts=LEVELS, can_turn_off=True))
OLDER = ModelInfo(id="claude-opus-4-8", reasoning=Reasoning(efforts=LEVELS, can_turn_off=True))
UNKNOWN = ModelInfo(id="claude-next")
ADAPTIVE = {"type": "adaptive", "display": "summarized"}


@pytest.mark.parametrize(
    ("model", "effort", "fields"),
    [
        (OPUS, None, {"thinking": ADAPTIVE}),
        (OPUS, "high", {"thinking": ADAPTIVE, "output_config": {"effort": "high"}}),
        (OPUS, "none", {"thinking": ADAPTIVE, "output_config": {"effort": "low"}}),
        (OPUS, "enormous", {"thinking": ADAPTIVE}),
        (OLDER, "none", {"thinking": {"type": "disabled"}}),
        (SONNET, "none", {"thinking": {"type": "between_tools"}}),
        (HAIKU, None, {}),
        (HAIKU, "none", {}),
        (HAIKU, "on", {"thinking": {"type": "enabled", "budget_tokens": 16_000}}),
        (UNKNOWN, None, {}),
        (UNKNOWN, "high", {"thinking": ADAPTIVE, "output_config": {"effort": "high"}}),
        (UNKNOWN, "none", {"thinking": {"type": "disabled"}}),
    ],
)
async def test_the_level_of_thinking_is_said_the_way_the_model_knows(model, effort, fields):
    body = json.loads((await official(asking(model=model, effort=effort))).content)
    assert {name: body[name] for name in ("thinking", "output_config") if name in body} == fields


@pytest.mark.parametrize(("room", "budget"), [(5_000, 2_500), (2_048, 1_024), (2_000, None)])
async def test_thinking_in_tokens_leaves_room_for_the_answer(server, http, room, budget):
    body = await body_of(server, http, asking(model=HAIKU, effort="on", max_output=room))
    assert body.get("thinking", {}).get("budget_tokens") == budget


async def test_another_server_is_only_told_to_think_when_the_person_wants_it(server, http):
    assert "thinking" not in await body_of(server, http, asking())
    assert (await body_of(server, http, asking(effort="low")))["output_config"] == {"effort": "low"}


# ---- thinking goes back only into the same conversation ----


async def test_an_answer_goes_back_exactly_with_the_order_of_its_keys(server, http):
    strange = {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "caller": {"type": "direct"}, "input": {}}
    frames = block(1, {"type": "input_json_delta", "partial_json": '{"unit":"C","city":"Paris"}'}, **strange)
    server.will(stream(start(), *thinking(0, "Plan.", "EqQB"), *frames, end("tool_use"), STOP))
    events = await ask(server, http, asking(tools=[WEATHER]))
    body = await body_of(server, http, asking(user("Hello"), answered(events), tools=[WEATHER]))
    signed = {"type": "thinking", "thinking": "Plan.", "signature": "EqQB"}
    expected = [signed, strange | {"input": {"unit": "C", "city": "Paris"}}]
    assert json.dumps(blocks_of(body)) == json.dumps(expected)


CHANGES = {
    "an edited earlier message": {"first": "Goodbye"},
    "another system prompt": {"system": "Be long."},
    "another list of tools": {"tools": [CLOCK]},
    "another description of a tool": {"tools": [ToolSpec("get_weather", "New", WEATHER.schema), CLOCK]},
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
async def test_thinking_from_before_a_change_stays_out_and_from_after_it_goes_back(server, http, change):
    def chat(*later, first="Hello", **changes) -> Request:
        return asking(user(first), *later, **{"tools": [WEATHER, CLOCK]} | changes)

    server.will(stream(*A01), stream(*thinking_answer("18 C.", "Two")))
    called = answered(await ask(server, http, chat()))
    told = answered(await ask(server, http, chat(called)))
    turns = [going_on(called, told), user("And now?")]

    assert signatures_in(await body_of(server, http, chat(*turns))) == ["EqQB", "Two"]

    server.will(stream(*thinking_answer("Changed.", "Three")))
    changed = answered(await ask(server, http, chat(*turns, **change)))
    body = server.received[-1].json
    assert signatures_in(body) == []
    assert [block["type"] for block in blocks_of(body)] == ["text", "tool_use", "tool_use", "text"]

    later = await body_of(server, http, chat(*turns, changed, user("Then?"), **change))
    assert signatures_in(later) == ["Three"]


async def test_a_model_with_a_token_budget_gets_its_thinking_back_whatever_changed(server, http):
    """It does not check what came before, and refuses to go on with tools when its thinking is missing."""
    server.will(stream(*A01))
    called = answered(await ask(server, http, asking(model=HAIKU, effort="on")))
    body = await body_of(server, http, asking(user("Edited"), called, model=HAIKU, effort="on"))
    assert signatures_in(body) == ["EqQB"]


class StrictAnthropic:
    """Signs its thinking with everything before it, and refuses thinking whose signature does not fit, like the
    newest models. Earlier thinking counts only as a chain: each block knows the one before it."""

    def __init__(self):
        self.refusals = 0
        self.answers = 0

    def __call__(self, received) -> Answer:
        body = received.json
        seen = [body.get("system"), sorted(body.get("tools", []), key=lambda tool: tool["name"])]
        before = ""
        for message in body["messages"]:
            for part in message["content"]:
                if part["type"] != "thinking":
                    seen.append([message["role"], part])
                elif part["signature"] != self.sign(seen, before):
                    self.refusals += 1
                    return refused(FORGED)
                else:
                    before = part["signature"]
        self.answers += 1
        return stream(*thinking_answer(f"Answer {self.answers}", self.sign(seen, before)))

    @staticmethod
    def sign(seen: list, before: str) -> str:
        return hashlib.sha256(json.dumps([seen, before], sort_keys=True).encode()).hexdigest()


async def test_a_strict_server_never_finds_a_wrong_signature(server, http):
    strict = StrictAnthropic()
    server.on("/v1/messages", strict)
    turns, now = [], {"tools": [WEATHER], "system": "Be brief."}

    async def say(words: str) -> int:
        """How many earlier answers still had their thinking."""
        turns.append(user(words))
        events = await ask(server, http, asking(*turns, **now))
        turns.append(answered(events))
        return len(signatures_in(server.received[-1].json))

    assert [await say(f"Message {number}") for number in range(3)] == [0, 1, 2]
    now["tools"] = [CLOCK, WEATHER]
    assert [await say("With a new tool"), await say("And again")] == [0, 1]
    now["tools"] = [WEATHER]
    assert await say("Without it") == 3, "the first answers fit again, those with the new tool do not"
    del turns[:2]
    assert [await say("After the oldest turn was dropped"), await say("Go on")] == [0, 1]
    turns[2] = user("Edited")
    assert await say("After an edit") == 0
    assert strict.refusals == 0 and strict.answers == len(server.received)


# ---- the provider's own web search ----

RESULTS = [{"type": "web_search_result", "url": "https://a.example/1", "title": "One", "encrypted_content": "Eq8C"}]
FOUND = block(1, type="web_search_tool_result", tool_use_id="srvtoolu_1", content=RESULTS)


def cited(url: str, title: str | None) -> dict:
    place = {
        "type": "web_search_result_location",
        "url": url,
        "title": title,
        "cited_text": "...",
        "encrypted_index": "Eo8B",
    }
    return {"type": "citations_delta", "citation": place}


SEARCHED = [
    start(),
    *call(0, "srvtoolu_1", "web_search", '{"query": "', 'claude"}', kind="server_tool_use"),
    *FOUND,
    *block(
        2,
        cited("https://a.example/1", "One"),
        {"type": "text_delta", "text": "It is out"},
        cited("https://a.example/1", "One"),
        cited("https://b.example/2", None),
        type="text",
        text="",
        citations=[],
    ),
    end("end_turn"),
    STOP,
]


async def test_a_search_shows_its_words_and_the_pages_the_answer_cites(server, http, every_way):
    server.will(stream(*SEARCHED))
    events = await ask(server, http, asking(web_search=True))
    assert events[1:-2] == [
        ProviderSearch("srvtoolu_1", "claude"),
        ProviderSearch("srvtoolu_1", "claude", done=True),
        Sources([Source("https://a.example/1", "One")]),
        TextDelta("It is out"),
        Sources([Source("https://b.example/2")]),
    ]
    assert events[-1].reason == "stop"
    assert server.request.json["tools"] == [{"type": "web_search_20250305", "name": "web_search"}]


async def test_a_search_goes_back_whole_as_long_as_searching_is_on(server, http):
    server.will(stream(*SEARCHED))
    turns = [user("News?"), answered(await ask(server, http, asking(user("News?"), web_search=True))), user("More")]
    on = blocks_of(await body_of(server, http, asking(*turns, web_search=True)))
    assert [part["type"] for part in on] == ["server_tool_use", "web_search_tool_result", "text"]
    assert on[1]["content"] == RESULTS and len(on[2]["citations"]) == 3
    off = blocks_of(await body_of(server, http, asking(*turns)))
    assert off == [{"type": "text", "text": "It is out"}]


async def test_a_failed_search_is_over_too(server, http):
    failed = {"type": "web_search_tool_result_error", "error_code": "unavailable"}
    over = block(1, type="web_search_tool_result", tool_use_id="srvtoolu_1", content=failed)
    server.will(stream(*SEARCHED[:5], *over, *text(2, "No luck."), end("end_turn"), STOP))
    events = await ask(server, http, asking(web_search=True))
    assert events[2] == ProviderSearch("srvtoolu_1", "claude", done=True) and text_of(events) == "No luck."


async def test_a_search_that_was_stopped_during_a_pause_does_not_spoil_the_chat(server, http):
    server.will(stream(*A07))
    paused = answered(await ask(server, http, asking(web_search=True)))
    body = await body_of(server, http, asking(user("Hello"), paused, user("Never mind"), web_search=True))
    assert blocks_of(body) == []


async def test_a_paused_answer_and_its_rest_are_one_message(server, http):
    server.will(stream(*A07))
    turns = [user("Hello"), answered(await ask(server, http, asking(web_search=True)))]
    server.will(stream(start(), *FOUND, *text(2, "Done."), end("end_turn"), STOP))
    rest = await ask(server, http, asking(*turns, web_search=True))
    assert rest[1] == ProviderSearch("srvtoolu_1", "", done=True)
    turns[1] = going_on(turns[1], answered(rest))
    body = await body_of(server, http, asking(*turns, user("More"), web_search=True))
    assert [message["role"] for message in body["messages"]] == ["user", "assistant", "user"]
    assert [part["type"] for part in blocks_of(body)] == ["server_tool_use", "web_search_tool_result", "text"]


# ---- refusals ----


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (refused("invalid x-api-key", "authentication_error", 401), "bad_key"),
        (refused("Your credit balance is too low to access the Anthropic API.", "billing_error", 402), "no_credit"),
        (refused("Overloaded", "overloaded_error", 529), "overloaded"),
        (refused("prompt is too long: 1000250 tokens > 1000000 maximum"), "context_too_long"),
        (refused("model: claude-x", "not_found_error", 404), "unknown_model"),
        (
            refused("Monthly limit.", "rate_limit_error", 429, details={"error_code": "enforced_spend_limit_reached"}),
            "no_credit",
        ),
    ],
)
async def test_a_refused_request_says_why(server, http, no_waiting, answer, kind):
    server.on("/v1/messages", answer)
    (error,) = await ask(server, http)
    assert error.kind == kind and KEY not in str(error.as_dict())


@pytest.mark.parametrize(
    ("field", "quirk", "gone"),
    [
        ("output_config.effort", "reasoning", {"thinking", "output_config"}),
        ("thinking.adaptive.display", "reasoning", {"thinking", "output_config"}),
        ("effort", "reasoning", {"thinking", "output_config"}),
        ("cache_control", "cache_control", {"cache_control"}),
        ("temperature", "temperature", {"temperature"}),
        ("tools", "tools", {"tools"}),
    ],
)
async def test_a_refused_field_is_left_out_and_remembered(server, http, field, quirk, gone):
    request = asking(tools=[CLOCK], effort="high", params={"temperature": 0.5})
    server.will(refused(f"{field}: Extra inputs are not permitted"), stream(*A04))
    events = await ask(server, http, request)
    assert events[:3] == [Learned(quirk), ASKED, TextDelta("Hi")]
    first, second = (received.json for received in server.received)
    assert first.keys() - second.keys() == gone

    known = await body_of(server, http, request, quirks={OPUS.id: [quirk], "another": ["stream"]})
    assert known == second


@pytest.mark.parametrize("why", ["JSON schema is invalid.", "Extra inputs are not permitted"])
async def test_one_tool_that_is_refused_is_named_and_does_not_cost_the_others(server, http, why):
    """Tools come from other people's servers, and one odd schema would stop every message."""
    server.will(refused(f"tools.1.custom.input_schema: {why}"))
    (error,) = await ask(server, http, asking(tools=[WEATHER, CLOCK]))
    assert error.message == "Testhost did not accept the tool get_weather. Switch it off for this chat, and try again."
    assert len(server.received) == 1


async def test_pictures_become_words_when_the_model_refuses_them(server, http):
    server.will(refused("messages.0.content.0.image: Extra inputs are not permitted"), stream(*A04))
    events = await ask(server, http, asking(user(PNG, "What is this?")))
    assert events[0] == Learned("images")
    assert [part["type"] for part in blocks_of(server.received[1].json, "user")] == ["text", "text"]


@pytest.mark.parametrize(
    ("detail", "words"),
    [
        (
            "messages.0.content.1.image.source.base64: image exceeds 5 MB maximum",
            "a picture",
        ),
        ("messages.2.content.0.tool_result.content.1.image.source.base64.data: Could not process image", "a picture"),
        ("messages.0.content.0.pdf.source.base64.data: The PDF specified was not valid.", "a PDF"),
    ],
)
async def test_a_refused_file_is_named_and_the_person_hears_what_to_do(server, http, detail, words):
    server.will(refused(detail))
    (error,) = await ask(server, http, asking(user("Look", PNG)))
    assert (error.kind, error.status, error.detail) == ("invalid_request", 400, detail)
    assert error.message.startswith(f"Testhost did not accept {words} in this chat") and "again" in error.message


async def test_a_refused_field_nobody_sent_is_an_error(server, http):
    server.will(refused("metadata: Extra inputs are not permitted"))
    (error,) = await ask(server, http)
    assert error.kind == "unsupported_parameter"


# ---- models ----


def supported(**names: bool) -> dict:
    return {name: {"supported": value} for name, value in names.items()}


LISTED = {
    "id": "claude-opus-5-6",
    "type": "model",
    "display_name": "Claude Opus 5.6",
    "created_at": "2026-12-01T00:00:00Z",
    "retires_at": None,
    "lifecycle": "active",
    "max_input_tokens": 1_000_000,
    "max_tokens": 128_000,
    "capabilities": {
        **supported(image_input=True, pdf_input=True),
        "server_tools": {"supported": True, **supported(web_search=True, code_execution=True)},
        "thinking": {
            "supported": True,
            "types": supported(adaptive=True, enabled=False, disabled=False, between_tools=False),
        },
        "effort": {"supported": True, **supported(low=True, medium=True, high=True, xhigh=True, max=True)},
    },
}


async def models(server, http, *entries, **page) -> list[ModelInfo]:
    server.will(reply({"data": list(entries), "has_more": False} | page))
    return await Adapter().models(http, server.target())


async def test_the_list_says_what_a_model_can_do(server, http):
    (model,) = await models(server, http, LISTED)
    assert model == ModelInfo(
        id="claude-opus-5-6",
        name="Claude Opus 5.6",
        context=1_000_000,
        max_output=128_000,
        images=True,
        pdfs=True,
        web_search=True,
        reasoning=Reasoning(efforts=LEVELS, can_turn_off=False),
        released="2026-12-01",
    )
    assert server.request.path == "/v1/models?limit=1000"
    assert server.request.headers["x-api-key"] == KEY and server.request.headers["anthropic-version"]


async def test_what_the_list_leaves_open_stays_open(server, http):
    bare, empty = await models(server, http, {"id": "ok"}, {"id": "n", "capabilities": None, "max_tokens": None})
    assert bare.model_dump(exclude_unset=True) == {"id": "ok"}
    assert empty.model_dump(exclude_unset=True) == {"id": "n"}


async def test_models_that_think_differently_are_told_apart(server, http):
    def thinks(effort: dict | None, **types: bool) -> dict:
        return {"id": "m", "capabilities": {"thinking": {"types": supported(**types)}, "effort": effort}}

    found = await models(
        server,
        http,
        thinks(supported(low=True, high=True, xhigh=False), adaptive=True, disabled=True),
        thinks(supported(low=True, high=True) | {"xhigh": None}, adaptive=True, between_tools=True),
        thinks(None, enabled=True, disabled=True),
        thinks(None, adaptive=False, enabled=False),
    )
    levels = Reasoning(efforts=["low", "high"], can_turn_off=True)
    assert [model.reasoning for model in found] == [levels, levels, Reasoning(default="none", can_turn_off=True), None]


async def test_retired_models_are_left_out_and_the_others_say_when_they_end(server, http):
    retired = LISTED | {"id": "old", "lifecycle": "retired"}
    ending = {
        "id": "b",
        "lifecycle": "deprecated",
        "retires_at": "2027-01-22T00:00:00Z",
        "created_at": "1970-01-01T00:00:00Z",
    }
    (model,) = await models(server, http, retired, ending)
    assert (model.id, model.ends, model.released) == ("b", "2027-01-22", None)


async def test_a_list_in_several_pages_is_read_to_its_end(server, http):
    server.will(
        reply({"data": [{"id": "claude-opus-5-6"}], "has_more": True, "last_id": "claude-opus-5-6"}),
        reply({"data": [{"id": "claude-haiku-5-5"}], "has_more": False, "last_id": "claude-haiku-5-5"}),
    )
    found = await Adapter().models(http, server.target())
    assert [model.id for model in found] == ["claude-opus-5-6", "claude-haiku-5-5"]
    assert server.received[1].path == "/v1/models?limit=1000&after_id=claude-opus-5-6"


async def test_a_server_that_never_ends_its_list_does_not_hold_podium_up(server, http):
    server.on("/v1/models", reply({"data": [{"id": "m"}], "has_more": True, "last_id": "m"}))
    assert {model.id for model in await Adapter().models(http, server.target())} == {"m"}
    assert len(server.received) == 2


async def test_a_list_with_ever_new_pages_ends_too(server, http):
    def page(_request):
        return reply({"data": [{"id": "m"}], "has_more": True, "last_id": str(len(server.received))})

    server.on("/v1/models", page)
    async with asyncio.timeout(20):
        assert {model.id for model in await Adapter().models(http, server.target())} == {"m"}


async def test_broken_entries_of_a_list_are_skipped(server, http):
    entries = [{"id": "ok", "capabilities": ["vision"]}, {"name": "no id"}, "id", None]
    assert [model.id for model in await models(server, http, *entries)] == ["ok"]
    assert await models(server, http, data=None) == []


async def test_a_list_in_another_form_is_empty_and_no_crash(server, http):
    server.will(reply([{"id": "m"}]))
    assert await Adapter().models(http, server.target()) == []


async def test_a_wrong_key_fails_the_list(server, http):
    server.will(refused("invalid x-api-key", "authentication_error", 401))
    with pytest.raises(ProviderError) as caught:
        await Adapter().models(http, server.target())
    assert caught.value.kind == "bad_key"


@pytest.mark.parametrize("texts", [["Hello"], []])
async def test_there_are_no_embeddings(server, http, texts):
    with pytest.raises(ProviderError) as caught:
        await Adapter().embed(http, server.target(), "claude-opus-5-6", texts)
    assert caught.value.kind == "invalid_request" and "Testhost" in caught.value.message
    assert server.received == []


async def test_pictures_and_recordings_need_another_provider(server, http):
    with pytest.raises(ProviderError, match="Testhost has no models that make pictures"):
        await Adapter().draw(http, server.target(), Drawing(ModelInfo(id="claude-opus-5-6"), "A fox"))
    with pytest.raises(ProviderError, match="Testhost has no models that write down recordings"):
        await Adapter().transcribe(http, server.target(), "claude-opus-5-6", Recording(b"RIFF", "audio/wav"))
    assert server.received == []
