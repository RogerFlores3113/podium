"""Chat Completions: what goes out to each provider that speaks it, and what comes back."""

import asyncio
import json
import re

import pytest

from app.providers.base import (
    Done,
    Image,
    ImageMade,
    Learned,
    ModelInfo,
    Pdf,
    Reasoning,
    ReplyTurn,
    Request,
    Step,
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
from app.providers.openai_chat import Adapter, tool_schema
from tests.providers.wire import KEY, NOTHING, Answer, calls_of, collect, event, reasoning_of, reply, sse, text_of

MODEL = ModelInfo(id="m-1", images=True, reasoning=Reasoning(efforts=["low", "high"], can_turn_off=True))
CLAUDE = ModelInfo(id="anthropic/claude-opus-5.6", images=True, reasoning=Reasoning(efforts=["low", "high"]))
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
WEATHER = ToolSpec("get_weather", "Current weather for a city", CITY)
CLOCK = ToolSpec("get_time", "The time of day", {"type": "object", "properties": {}})
PNG = Image(b"\x89PNG", "image/png")
PNG_PART = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw=="}}
PDF = Pdf(b"%PDF", "report.pdf", "Sales went up.")
PDF_TEXT = '<file name="report.pdf">\nSales went up.\n</file>'

# ---- streams: the cases C01 to C25 of the research notes ----


def piece(delta: dict | None, reason: str | None = None, **more) -> dict:
    """One event of a stream."""
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": reason}], **more}


def full(delta: dict | None, reason: str | None = None, usage: dict | None = None) -> dict:
    """The same with everything OpenAI puts into it. Without a delta there are no choices either."""
    head = {"id": "chatcmpl-1", "object": "chat.completion.chunk", "created": 1766570000, "model": "m-1"}
    choice = {"index": 0, "delta": delta, "logprobs": None, "finish_reason": reason}
    choices = [] if delta is None else [choice]
    return {**head, "system_fingerprint": "fp_1", "choices": choices, "usage": usage}


def call(index: int | None = None, id: str | None = None, name: str | None = None, arguments=None, **more) -> dict:
    """A piece of a tool call with only the given keys."""
    place = {} if index is None else {"index": index}
    known = {} if id is None else {"id": id, "type": "function"}
    function = {} if name is None else {"name": name}
    return place | known | {"function": function | ({} if arguments is None else {"arguments": arguments})} | more


def calling(*calls: dict, reason: str | None = None, **delta) -> dict:
    return piece({**delta, "tool_calls": list(calls)}, reason)


def tokens(prompt: int, completion: int, **more) -> dict:
    counts = {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}
    return {"usage": counts | more}


STOP = piece({}, "stop")
END = "[DONE]"
NO_DETAILS = {"prompt_tokens_details": {"cached_tokens": 0}, "completion_tokens_details": {"reasoning_tokens": 0}}

C01 = [
    full({"role": "assistant", "content": ""}),
    full({"content": "Hello"}),
    full({"content": " there"}),
    full({}, "stop"),
    full(None, usage=tokens(19, 10, **NO_DETAILS)["usage"]),
    END,
]
C02 = [
    {"choices": [], "prompt_filter_results": [{"prompt_index": 0, "content_filter_results": {}}]},
    piece({"role": "assistant", "content": None}, **tokens(5, 0)),
    piece({"content": "Hi"}, **tokens(5, 1)),
    piece(None, "stop", **tokens(5, 2)),
]
C03 = [
    piece({"role": "assistant", "content": "Hi"}, x_groq={"id": "req_1"}),
    piece({}, "stop", x_groq={"id": "req_1", **tokens(5, 1)}),
    END,
]
C04 = [piece({"content": "Hel"}), END]
C05 = [
    calling(role="assistant", content=None),
    calling(
        call(0, "call_other", "other", "{}"),
        call(1, "call_files", "list_files"),
        call(1, arguments='{"path"'),
    ),
    calling(call(1, arguments=": "), call(1, arguments='"."}')),
    piece({}, "tool_calls"),
    END,
]
C06 = [
    calling(call(0, "call_a", "get_weather", "")),
    calling(call(1, "call_b", "get_weather", "")),
    calling({"index": 0, "id": None, "function": {"name": None, "arguments": '{"city":'}}),
    calling({"index": 1, "id": "call_b", "function": {"name": None, "arguments": '{"city":"Rome"}'}}),
    calling({"index": 0, "id": "", "function": {"arguments": '"Paris"}'}}),
    piece({}, "tool_calls"),
    END,
]
C07 = [
    calling(
        call(name="get_weather", arguments={"city": "Paris"}), call(name="get_time", arguments=""), role="assistant"
    ),
    STOP,
    END,
]
C08 = [calling(call(0, "call_a", "write_file", '{"text":"half a sen')), piece({}, "length"), END]
C09 = [calling(call(0, "call_a", "get_weather", '{"city": Paris}'), reason="tool_calls"), END]
C10 = [
    piece({"role": "assistant", "content": None, "reasoning_content": ""}),
    piece({"content": None, "reasoning_content": "Think."}),
    piece({"content": "Hi", "reasoning_content": None}),
    piece(
        {"content": ""},
        "stop",
        **tokens(
            9,
            4,
            prompt_cache_hit_tokens=0,
            prompt_cache_miss_tokens=9,
            completion_tokens_details={"reasoning_tokens": 2},
        ),
    ),
    END,
]
C11 = [
    piece({"role": "assistant", "content": ""}),
    piece({"reasoning": "Think."}),
    piece({"content": "Hi"}, "stop"),
    END,
]
C12 = [
    piece({"role": "assistant", "reasoning": "Think.", "reasoning_content": "Think."}),
    piece({"content": "Hi"}, "stop"),
    END,
]
SIGNED = {"format": "anthropic-claude-v1", "index": 0}
SEALED = {"type": "reasoning.encrypted", "data": "AAAA", "format": "openai-responses-v1", "id": "rs_1", "index": 1}
PARIS = call(0, "toolu_1", "get_weather", '{"city":"Paris"}')
C13 = [
    piece(
        {
            "role": "assistant",
            "content": "",
            "reasoning": "Check ",
            "reasoning_details": [{"type": "reasoning.text", "text": "Check ", **SIGNED}],
        }
    ),
    piece(
        {
            "content": "",
            "reasoning": "Paris",
            "reasoning_details": [{"type": "reasoning.text", "text": "Paris", **SIGNED}],
        }
    ),
    piece({"content": "", "reasoning_details": [{"type": "reasoning.text", "signature": "EqQB", **SIGNED}]}),
    piece({"content": "", "reasoning_details": [SEALED]}),
    calling(PARIS, reason="tool_calls"),
    END,
]
C13_DETAILS = [{"type": "reasoning.text", "text": "Check Paris", "signature": "EqQB", **SIGNED}, SEALED]
C14 = [
    piece({"role": "assistant", "content": "<th"}),
    piece({"content": "ink>plan</"}),
    piece({"content": "think>\n"}),
    piece({"content": "\nUse a <b> tag"}),
    STOP,
    END,
]
C15 = [piece({"content": "<think>plan plan"}), piece({}, "length"), END]
C16 = [piece({"content": "plan\n</thi"}), piece({"content": "nk>\n\nHi"}, "stop"), END]
C17 = [piece({"content": "Put it in `<think>` tags."}, "stop"), END]
C18 = [
    piece({"role": "assistant", "content": ""}),
    piece({"content": [{"type": "thinking", "thinking": [{"type": "text", "text": "Think."}]}]}),
    piece({"content": [{"type": "text", "text": "Hi"}, {"type": "reference", "reference_ids": [1]}]}),
    piece({"content": " there"}, "stop"),
    END,
]
HEL = piece({"content": "Hel"})
BROKE = "an error was encountered while running the model"
C19 = [HEL, {"error": {"message": BROKE, "type": "api_error", "param": None, "code": None}}, END]
C20 = [HEL, {"error": {"code": 500, "message": "Compute error.", "type": "server_error"}}]
GONE = {"code": 502, "message": "Provider disconnected", "metadata": {"error_type": "provider_unavailable"}}
C21 = [{"id": "gen-1", **HEL}, {"id": "gen-1", "error": GONE, **piece({"content": ""}, "error")}]
FULL = {"message": "Rate limit reached", "type": "tokens", "code": "rate_limit_exceeded"}
C22 = [event({"error": FULL, "status_code": 429}, "error")]
SIGNATURE = {"google": {"thought_signature": "EpcC"}}
C23 = [
    calling(
        call(0, "function-call-1", "get_weather", '{"city":"Paris"}', extra_content=SIGNATURE),
        reason="tool_calls",
        role="assistant",
    ),
    END,
]
RAW_CALL = '<tool_call>\n{"name": "get_weather", "arguments": {"city": "Paris"}}\n</tool_call>'
C24 = [piece({"content": RAW_CALL}, "stop"), END]
SORRY = "I can't help with that."
C25 = [
    {
        "choices": [
            {
                "index": 0,
                "delta": {"role": "assistant", "refusal": SORRY, "new_field": {"a": 1}},
                "finish_reason": None,
                "native_finish_reason": None,
            }
        ],
        "service_tier": "default",
        "obfuscation": "x9",
    },
    piece({}, "eos"),
    END,
]

# ---- asking ----


def user(*blocks) -> UserTurn:
    return UserTurn([Text(block) if isinstance(block, str) else block for block in blocks])


def asking(*turns, **changes) -> Request:
    known = {"model": MODEL, "system": "Be brief.", "turns": list(turns) or [user("Hello")], "cache_key": "chat-1"}
    return Request(**known | changes)


async def ask(server, http, request: Request | None = None, **target) -> list:
    return await collect(Adapter().stream(http, server.target(**target), request or asking()))


async def body_of(server, http, request: Request, **target) -> dict:
    """What the server gets to read."""
    server.will(sse(*C01))
    assert text_of(await ask(server, http, request, **target)) == "Hello there"
    return server.received[-1].json


async def messages_of(server, http, request: Request, **target) -> list[dict]:
    """The same without the system message."""
    first, *messages = (await body_of(server, http, request, **target))["messages"]
    assert first["role"] == "system"
    return messages


def answered(events: list, *results: str) -> ReplyTurn:
    """The answer as the chat remembers it. Postgres sorts the keys of what it stores."""
    calls = [ToolCall(call.id, call.name, call.input) for call in calls_of(events)]
    outcomes = [
        ToolOutcome(call.id, call.name, [Text(result)])
        for call, result in zip(calls, results or ["18 C"] * 9, strict=False)
    ]
    return ReplyTurn(
        [Step(text_of(events), calls, outcomes, json.loads(json.dumps(events[-1].replay, sort_keys=True)))]
    )


async def goes_back(server, http, stream: list, model: ModelInfo = MODEL, **target) -> dict:
    """How an answer looks in the next request."""
    server.will(sse(*stream))
    events = await ask(server, http, asking(model=model, tools=[WEATHER]), **target)
    following = asking(user("Hello"), answered(events), user("More"), model=model, tools=[WEATHER])
    messages = await messages_of(server, http, following, **target)
    return next(message for message in messages if message["role"] == "assistant")


def kinds_of(events: list) -> list[str]:
    return [type(event).__name__ for event in events]


# ---- what comes back ----


async def test_text_arrives_as_it_is_written(server, http, every_way):
    server.will(sse(*C01))
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hello"), TextDelta(" there"), Usage(input=19, output=10)]
    assert events[-1].reason == "stop"


@pytest.mark.parametrize(("stream", "usage"), [(C02, Usage(input=5, output=2)), (C03, Usage(input=5, output=1))])
async def test_tokens_are_counted_wherever_a_server_puts_them(server, http, every_way, stream, usage):
    server.will(sse(*stream))
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hi"), usage]
    assert events[-1].reason == "stop"


async def test_everything_a_provider_says_about_the_tokens_is_kept(server, http):
    details = {
        "prompt_tokens_details": {"cached_tokens": 70, "cache_write_tokens": 20},
        "completion_tokens_details": {"reasoning_tokens": 5},
        "cost": 0.0125,
    }
    server.will(sse(piece({"content": "Hi"}, "stop"), {"choices": [], **tokens(100, 9, **details)}, END))
    server.will(sse(piece({"content": "Hi"}, "stop", **tokens(100, 9, prompt_cache_hit_tokens=60)), END))
    server.will(sse(piece({"content": "Hi"}, "stop"), END))
    counted = [[event for event in await ask(server, http) if isinstance(event, Usage)] for _ in range(3)]
    assert counted == [
        [Usage(input=100, output=9, cached=70, cache_write=20, reasoning=5, cost=0.0125)],
        [Usage(input=100, output=9, cached=60)],
        [],
    ]


@pytest.mark.parametrize(
    ("told", "cost"),
    [
        ({"cost_in_usd_ticks": 200_000_000}, 0.02),  # the example in the documentation of xAI
        ({"cost_in_usd_ticks": 200_000_000, "cost": 0.5}, 0.5),
        ({"cost_in_usd_ticks": "many"}, None),
        ({"cost": "0.0125"}, None),
        ({"cost": -1}, None),
        ({"cost": True}, None),
    ],
)
async def test_what_a_provider_says_about_the_price_is_only_believed_when_it_is_one(server, http, told, cost):
    server.will(sse(piece({"content": "Hi"}, "stop", **tokens(100, 9, **told)), END))
    [usage] = [event for event in await ask(server, http) if isinstance(event, Usage)]
    assert usage == Usage(input=100, output=9, cost=cost)


@pytest.mark.parametrize("stream", [C04, [HEL], [HEL, piece({}, "")]])
async def test_a_stream_without_a_reason_to_stop_was_interrupted(server, http, every_way, stream):
    server.will(sse(*stream))
    *events, error = await ask(server, http)
    assert text_of(events) == "Hel"
    assert error.kind == "interrupted"


async def test_two_calls_in_awkward_pieces_are_put_together(server, http, every_way):
    server.will(sse(*C05))
    events = await ask(server, http)
    assert events[:-1] == [
        ToolCallStarted("call_other", "other"),
        ToolCallStarted("call_files", "list_files"),
        ToolCallReady("call_other", "other", {}),
        ToolCallReady("call_files", "list_files", {"path": "."}),
    ]
    assert events[-1].reason == "tools"


async def test_calls_whose_pieces_are_mixed_stay_apart(server, http, every_way):
    server.will(sse(*C06))
    events = await ask(server, http)
    assert calls_of(events) == [
        ToolCallReady("call_a", "get_weather", {"city": "Paris"}),
        ToolCallReady("call_b", "get_weather", {"city": "Rome"}),
    ]
    assert events[-1].reason == "tools"


async def test_whole_calls_without_number_or_id_get_an_id_of_their_own(server, http, every_way):
    server.will(sse(*C07))
    events = await ask(server, http)
    first, second = calls_of(events)
    assert (first.name, first.input, second.name, second.input) == ("get_weather", {"city": "Paris"}, "get_time", {})
    assert first.id and second.id and first.id != second.id
    assert [event.id for event in events if isinstance(event, ToolCallStarted)] == [first.id, second.id]
    assert events[-1].reason == "tools"  # although the server says stop
    messages = await messages_of(server, http, asking(user("Hello"), answered(events), tools=[WEATHER]))
    assert [one["id"] for one in messages[1]["tool_calls"]] == [first.id, second.id]
    assert [message["tool_call_id"] for message in messages[2:]] == [first.id, second.id]


@pytest.mark.parametrize(
    "pieces",
    [
        # Several calls, all with the number 0, as some doors to Gemini send them.
        [call(0, "a", "f", '{"x":'), call(0, arguments="1}"), call(0, "b", "g", "{}")],
        # The id and the name again with every piece.
        [call(0, "a", "f", '{"x":'), call(0, "a", "f", "1}"), call(1, "b", "g", "{}")],
        # No numbers, but ids.
        [call(None, "a", "f", '{"x":'), call(None, "a", arguments="1}"), call(None, "b", "g", "{}")],
        # Neither of them in the later pieces.
        [call(None, "a", "f", '{"x":'), call(arguments="1}"), call(None, "b", "g", "{}")],
        # Whole calls under one id, or under one number without an id of their own.
        [call(None, "a", "f", '{"x":1}'), call(None, "a", "g", "{}")],
        [call(0, "a", "f", '{"x":1}'), call(0, None, "g", {})],
        # A whole call that is said twice, with an empty piece at the end.
        [call(0, "a", "f", '{"x":'), call(0, "a", "f", "1}"), call(0, "a", "f", '{"x":1}'), call(1, "b", "g", "")],
        # A call that never gets a name is no call.
        [call(0, "a", "f", '{"x":1}'), call(1, "b", "g", "{}"), call(2, "c", arguments="{}")],
    ],
)
async def test_calls_are_told_apart_however_a_server_marks_them(server, http, pieces):
    server.will(sse(*[calling(one) for one in pieces], piece({}, "tool_calls"), END))
    first, second = calls_of(await ask(server, http))
    assert first == ToolCallReady("a", "f", {"x": 1})
    assert (second.name, second.input, second.broken) == ("g", {}, None)
    assert second.id != "a"


async def test_an_id_that_comes_twice_is_replaced(server, http):
    server.will(sse(calling(call(0, "0", "f", "{}"), call(1, "0", "g", "{}")), piece({}, "tool_calls"), END))
    first, second = calls_of(await ask(server, http))
    assert first.id == "0" and second.id != "0"


async def test_a_tool_that_comes_back_in_another_spelling_is_recognized(server, http):
    """LM Studio shows a model all names in snake_case."""
    tools = [ToolSpec("webSearch", "", CITY), ToolSpec("get-time", "", CITY), ToolSpec("get_time", "", CITY)]
    names = ["web_search", "get_time", "Get_Time", "unknown"]
    calls = [call(number, str(number), name, "{}") for number, name in enumerate(names)]
    server.will(sse(calling(*calls), piece({}, "tool_calls"), END))
    events = await ask(server, http, asking(tools=tools))
    assert [one.name for one in calls_of(events)] == ["webSearch", "get_time", "get-time", "unknown"]


async def test_a_call_that_was_cut_off_never_runs(server, http, every_way):
    server.will(sse(*C08))
    events = await ask(server, http)
    assert events == [ToolCallStarted("call_a", "write_file"), Done("length", None)]


async def test_a_call_with_broken_arguments_says_so_and_goes_back_repaired(server, http, every_way):
    server.will(sse(*C09))
    events = await ask(server, http)
    assert calls_of(events) == [ToolCallReady("call_a", "get_weather", {}, broken='{"city": Paris}')]
    assert events[-1].reason == "tools"
    messages = await messages_of(server, http, asking(user("Hello"), answered(events), tools=[WEATHER]))
    assert messages[1]["tool_calls"][0]["function"] == {"name": "get_weather", "arguments": "{}"}


@pytest.mark.parametrize("arguments", ["[1]", '"Paris"', '{"x":NaN}', "{} {}"])
async def test_only_a_json_object_counts_as_arguments(server, http, arguments):
    server.will(sse(calling(call(0, "a", "f", arguments), reason="tool_calls"), END))
    assert calls_of(await ask(server, http)) == [ToolCallReady("a", "f", {}, broken=arguments)]


# ---- thinking ----


@pytest.mark.parametrize("stream", [C10, C11, C12, C14, C18])
async def test_thinking_is_shown_apart_from_the_answer(server, http, every_way, stream):
    server.will(sse(*stream))
    events = await ask(server, http)
    shown = {"Think.": "Hi", "plan": "Use a <b> tag"}
    assert (reasoning_of(events), text_of(events).removesuffix(" there")) in shown.items()
    assert events[-1].reason == "stop"


@pytest.mark.parametrize(
    ("stream", "message"),
    [
        (C10, {"role": "assistant", "content": "Hi", "reasoning_content": "Think."}),
        (C11, {"role": "assistant", "content": "Hi", "reasoning": "Think."}),
        (C12, {"role": "assistant", "content": "Hi", "reasoning_content": "Think."}),
        (C14, {"role": "assistant", "content": "Use a <b> tag"}),
    ],
)
async def test_thinking_goes_back_under_the_name_it_came_in(server, http, stream, message):
    """What stood in tags does not go back. The model's own template throws it away as well."""
    assert await goes_back(server, http, stream) == message


async def test_thinking_in_pieces_goes_back_as_one_and_in_order(server, http, every_way):
    server.will(sse(*C13))
    events = await ask(server, http, asking(tools=[WEATHER]), preset="openrouter")
    assert reasoning_of(events) == "Check Paris"
    assert calls_of(events) == [ToolCallReady("toolu_1", "get_weather", {"city": "Paris"})]
    following = asking(user("Hello"), answered(events), tools=[WEATHER])
    messages = await messages_of(server, http, following, preset="openrouter")
    assert messages[1:] == [
        {
            "role": "assistant",
            "content": None,
            "reasoning_details": C13_DETAILS,
            "tool_calls": [
                {
                    "id": "toolu_1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": "toolu_1", "content": "18 C"},
    ]


async def test_each_part_of_the_thinking_begins_a_new_paragraph(server, http):
    def summary(index: int, text: str) -> dict:
        return {"type": "reasoning.summary", "summary": text, "format": "openai-responses-v1", "index": index}

    pieces = [summary(0, "First "), summary(0, "thought."), summary(1, "Second."), SEALED | {"index": 2}]
    server.will(sse(*[piece({"reasoning_details": [one]}) for one in pieces], piece({"content": "Hi"}, "stop"), END))
    events = await ask(server, http, preset="openrouter")
    assert reasoning_of(events) == "First thought.\n\nSecond."
    messages = await messages_of(
        server, http, asking(user("Hello"), answered(events), user("More")), preset="openrouter"
    )
    assert messages[1]["reasoning_details"] == [
        summary(0, "First thought."),
        summary(1, "Second."),
        SEALED | {"index": 2},
    ]


async def test_thinking_that_was_cut_before_its_signature_does_not_go_back(server, http):
    unsigned = {"type": "reasoning.text", "text": "Hm.", **SIGNED}
    plain = {"type": "reasoning.text", "text": "Hm.", "format": "unknown", "index": 1}
    stream = [piece({"reasoning_details": [unsigned, plain]}), piece({"content": "Hi"}, "stop"), END]
    assert (await goes_back(server, http, stream, preset="openrouter"))["reasoning_details"] == [plain]


async def test_a_thinking_tag_that_never_closes_leaves_no_answer(server, http, every_way):
    server.will(sse(*C15))
    events = await ask(server, http)
    assert (reasoning_of(events), text_of(events)) == ("plan plan", "")
    assert events[-1] == Done("length", None)


async def test_an_answer_that_talks_about_the_tag_is_shown_as_it_is(server, http, every_way):
    server.will(sse(*C17))
    events = await ask(server, http)
    assert (reasoning_of(events), text_of(events)) == ("", "Put it in `<think>` tags.")


@pytest.mark.parametrize(
    "text",
    [
        "Close it with `</think>`.",
        "```\n<think>\n</think>\n```\nDone.",
        "It ends with this:\n\n  ```html\n</think>\n  ```\nDone.",
        "~~~\n</think>",
        "a</think>\nb",
        "x\n</thinking>\ny",
    ],
)
async def test_a_closing_tag_inside_an_answer_is_part_of_it(server, http, every_way, text):
    server.will(sse(piece({"content": text}, "stop"), END))
    events = await ask(server, http)
    assert text_of(events) == text
    assert not [event for event in events if isinstance(event, Learned)]


async def test_a_model_that_begins_in_the_middle_of_its_thinking_is_found_out(server, http, every_way):
    """Some templates put the opening tag into the question. The next answer is read the right way."""
    server.will(sse(*C16), sse(*C16))
    events = await ask(server, http)
    assert text_of(events) == "plan\nHi"
    assert [event for event in events if isinstance(event, Learned)] == [Learned("starts_thinking")]
    events = await ask(server, http, quirks={"m-1": ["starts_thinking"]})
    assert (reasoning_of(events), text_of(events)) == ("plan\n", "Hi")
    assert "Learned" not in kinds_of(events)


async def test_code_inside_the_thinking_does_not_hide_its_end(server, http, every_way):
    server.will(sse(piece({"content": "Try:\n```py\nx = 1\n```\n</think>\nHi"}, "stop"), END))
    events = await ask(server, http)
    assert Learned("starts_thinking") in events and text_of(events).endswith("```\nHi")


async def test_thinking_that_was_over_at_once_is_found_out_too(server, http, every_way):
    server.will(sse(piece({"content": "\n</think>"}), piece({"content": "\n\nHi"}, "stop"), END))
    events = await ask(server, http)
    assert text_of(events).strip() == "Hi" and "</think>" not in text_of(events)
    assert Learned("starts_thinking") in events


async def test_an_answer_without_a_closing_tag_is_not_lost_to_the_thinking(server, http, every_way):
    """The model is known to begin in its thinking, and this time it did not."""
    known = {"quirks": {"m-1": ["starts_thinking"]}}
    server.will(sse(piece({"content": "Hello"}, "stop"), END), sse(piece({"content": "Hello"}, "length"), END))
    assert text_of(await ask(server, http, **known)) == "Hello"
    assert text_of(await ask(server, http, **known)) == ""  # cut off while it was thinking
    server.will(sse(*C01), sse(*C10))
    events = await ask(server, http, asking(effort="none"), **known)
    assert events[0] == TextDelta("Hello")
    events = await ask(server, http, **known)
    assert (reasoning_of(events), text_of(events)) == ("Think.", "Hi")


async def test_tags_are_only_text_once_the_thinking_came_in_a_field(server, http, every_way):
    server.will(sse(piece({"reasoning": "Hm."}), piece({"content": "<think>x</think>"}, "stop"), END))
    events = await ask(server, http)
    assert (reasoning_of(events), text_of(events)) == ("Hm.", "<think>x</think>")


# ---- errors and other endings ----


@pytest.mark.parametrize(
    ("stream", "text", "kind", "detail"),
    [
        (C19, "Hel", "overloaded", BROKE),
        (C20, "Hel", "overloaded", "Compute error."),
        (C21, "Hel", "overloaded", "Provider disconnected"),
        (C22, "", "rate_limit", "Rate limit reached"),
        ([event("Something broke", "error")], "", "overloaded", "Something broke"),
        ([HEL, STOP, {"error": "It broke after all"}], "Hel", "overloaded", "It broke after all"),
        ([HEL, piece({}, "error")], "Hel", "overloaded", ""),
        ([HEL, piece({}, "insufficient_system_resource")], "Hel", "overloaded", ""),
    ],
)
async def test_an_error_in_the_middle_keeps_the_text_before_it(server, http, every_way, stream, text, kind, detail):
    server.will(sse(*stream))
    *events, error = await ask(server, http)
    assert text_of(events) == text
    assert (error.kind, error.detail) == (kind, detail)


async def test_a_refusal_is_shown_and_named(server, http, every_way):
    server.will(sse(*C25))
    assert await ask(server, http) == [TextDelta(SORRY), Done("refusal", None)]


@pytest.mark.parametrize(
    ("said", "reason"),
    [
        ("stop", "stop"),
        ("eos", "stop"),
        ("length", "length"),
        ("max_tokens", "length"),
        ("model_length", "length"),
        ("model_context_window_exceeded", "length"),
        ("content_filter", "filtered"),
        ("sensitive", "filtered"),
    ],
)
async def test_every_reason_to_stop_is_understood(server, http, said, reason):
    server.will(sse(piece({"content": "Hi"}), piece({}, said), END))
    assert (await ask(server, http))[-1].reason == reason


async def test_a_call_that_a_server_left_in_the_text_is_shown_and_not_run(server, http, every_way):
    server.will(sse(*C24))
    events = await ask(server, http)
    assert (text_of(events), calls_of(events), events[-1].reason) == (RAW_CALL, [], "stop")


async def test_pictures_that_a_model_made_arrive_and_go_back(server, http, every_way):
    images = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw=="}}]
    linked = [{"type": "image_url", "image_url": {"url": "https://example.com/a.png"}}]
    stream = [
        piece({"content": "Here."}),
        piece({"content": "", "images": images}),
        piece({"images": linked}, "stop"),
        END,
    ]
    server.will(sse(*stream))
    events = await ask(server, http, preset="openrouter")
    assert [event for event in events if isinstance(event, ImageMade)] == [ImageMade(b"\x89PNG", "image/png")]
    message = await goes_back(server, http, stream, preset="openrouter")
    assert message == {"role": "assistant", "content": "Here.", "images": images}


# ---- the transport, as this adapter uses it ----


@pytest.mark.parametrize(
    ("pieces", "text"),
    [
        (
            [
                b'data: {"choices":[{"index":0,"delta":{"content":"a\xe2\x80\xa8b\xe2\x80\xa9c\xc2\x85d"},'
                b'"finish_reason":null}]}\n\ndata: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\n'
                b"data: [DONE]\n\n"
            ],
            "a\u2028b\u2029c\u0085d",
        ),
        (
            [
                b'data: {"choices":[{"index":0,"delta":{"content":"H"},"finish_reason":null}]}\r',
                b"\n\r",
                b'\ndata: {"choices":[{"index":0,"delta":{"content":"i"},"finish_reason":"stop"}]}\r\n\r\n'
                b"data: [DONE]\r\n\r\n",
            ],
            "Hi",
        ),
        (
            [b'data: {"choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":"stop"}]}\r\rdata: [DONE]\r\r'],
            "Hi",
        ),
        (
            [
                b"\xef\xbb\xbf: OPENROUTER PROCESSING\n\n:\n\nretry: 3000\nid: 7\nfoo: bar\n"
                b'data:{"choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":"stop"}]}\n\ndata: [DONE] \n\n'
            ],
            "Hi",
        ),
        (
            [
                b'data: {"choices":[{"index":0,\ndata: "delta":{"content":"Hi"},\n'
                b'data: "finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
            ],
            "Hi",
        ),
        (
            [
                b'data: {"choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":null}]}\n\n'
                b'data: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}'
            ],
            "Hi",
        ),
        (
            [
                b'data: {"choices":[{"index":0,"delta":{"content":"\xc3',
                b"\xa9\xf0\x9f",
                b'\x99\x82"},"finish_reason":"stop"}]}\n\n',
                b"data: [DONE]\n\n",
            ],
            "\u00e9\U0001f642",
        ),
    ],
    ids=["T01", "T02", "T03", "T04", "T05", "T06", "T07"],
)
async def test_a_stream_is_read_right_however_it_is_written(server, http, every_way, pieces, text):
    server.will(sse(*pieces))
    events = await ask(server, http)
    assert text_of(events) == text
    assert events[-1].reason == "stop"


async def test_a_lost_connection_keeps_the_text_before_it(server, http, every_way):
    cut = (
        b'data: {"choices":[{"index":0,"delta":{"content":"Hel"},"finish_reason":null}]}\n\n'
        b'data: {"choices":[{"index":0,"delta":{"content":"lo \xf0\x9f'
    )
    server.will(sse(cut, end="cut"))
    *events, error = await ask(server, http)
    assert (text_of(events), error.kind) == ("Hel", "interrupted")
    assert len(server.received) == 1  # what was shown is not asked for again


async def test_an_answer_in_one_piece_is_read_like_a_stream(server, http):
    message = {"role": "assistant", "content": "Hi"}
    whole = {"id": "x", "object": "chat.completion", "choices": [{"index": 0, "message": message}], **tokens(3, 1)}
    whole["choices"][0]["finish_reason"] = "stop"
    server.will(reply(whole))
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hi"), Usage(input=3, output=1)]
    assert events[-1].reason == "stop"


@pytest.mark.parametrize(
    ("answer", "kind", "words"),
    [
        (reply({"error": {"message": "Provider returned error", "code": 502}}), "overloaded", "Provider returned"),
        (
            Answer(
                [b"<!DOCTYPE html><html><head><title>Login</title></head></html>"],
                headers={"Content-Type": "text/html"},
            ),
            "bad_response",
            "Login",
        ),
        (sse(), "interrupted", ""),
    ],
)
async def test_an_answer_that_is_no_stream_is_an_error(server, http, no_waiting, answer, kind, words):
    server.will(answer, answer, answer)
    [error] = await ask(server, http)
    assert error.kind == kind
    assert words in error.detail


async def test_nothing_at_all_is_said_in_plain_words(server, http):
    server.will(sse())
    [error] = await ask(server, http)
    assert error.message == "Testhost sent nothing back. Try again."


async def test_stopping_hangs_up_at_the_provider(server, http):
    server.will(sse(*C01[:2], asyncio.Event()))
    stream = Adapter().stream(http, server.target(), asking())
    assert await anext(stream) == TextDelta("Hello")
    await stream.aclose()
    await asyncio.wait_for(server.left.wait(), 1)


async def test_a_connection_dropped_before_the_first_byte_is_tried_again(server, http, no_waiting):
    server.will(NOTHING, sse(*C01))
    assert text_of(await ask(server, http)) == "Hello there"


async def test_a_finished_answer_does_not_wait_for_a_server_that_forgets_to_hang_up(server, http, monkeypatch):
    monkeypatch.setattr("app.providers.openai_chat.LAST_WORDS_SECONDS", 0.02)
    server.will(sse(*C01[:4], asyncio.Event()))
    events = await ask(server, http)
    assert (text_of(events), events[-1].reason) == ("Hello there", "stop")


async def test_a_connection_lost_after_the_reason_to_stop_does_no_harm(server, http):
    server.will(sse(*C01[:4], end="reset"))
    events = await ask(server, http)
    assert (text_of(events), events[-1].reason) == ("Hello there", "stop")


async def test_the_next_reply_uses_the_same_connection(server, http):
    server.will(sse(*C01), sse(*C05))
    await ask(server, http)
    await ask(server, http)
    assert server.connections == 1


# ---- what goes out ----

COUNTED = {"stream_options": {"include_usage": True}}
HIGH, NONE = {"reasoning_effort": "high"}, {"reasoning_effort": "none"}
DISABLED = {"thinking": {"type": "disabled"}}
NOT_ENABLED = {"reasoning": {"enabled": False}}
KEPT_NEAR = {"prompt_cache_key": "chat-1"}

# What goes out when nothing is set, what "high" adds, what "none" adds, and the name of the longest answer.
DIALECTS = {
    "custom": (COUNTED, HIGH, NONE, "max_tokens"),
    "openrouter": (
        COUNTED | {"provider": {"require_parameters": True}, "session_id": "chat-1"},
        {"reasoning": {"effort": "high"}},
        NOT_ENABLED,
        "max_tokens",
    ),
    "groq": (COUNTED | {"reasoning_format": "parsed"}, HIGH, NONE, "max_completion_tokens"),
    "mistral": (KEPT_NEAR, HIGH, NONE, "max_tokens"),
    "deepseek": (COUNTED, HIGH, DISABLED, "max_tokens"),
    "together": ({}, HIGH, NOT_ENABLED, "max_tokens"),
    "fireworks": (KEPT_NEAR | {"context_length_exceeded_behavior": "error"}, HIGH, NONE, "max_tokens"),
    "cerebras": (COUNTED | KEPT_NEAR, HIGH, NONE, "max_completion_tokens"),
    "huggingface": (COUNTED, HIGH, NONE, "max_tokens"),
    "moonshot": (COUNTED, HIGH, DISABLED, "max_tokens"),
    "zai": (COUNTED, HIGH, DISABLED, "max_tokens"),
    "nvidia": (COUNTED, HIGH, NONE, "max_tokens"),
    "deepinfra": (COUNTED, HIGH, NONE, "max_tokens"),
    "cohere": (COUNTED, HIGH, NONE, "max_tokens"),
    "lmstudio": (COUNTED, HIGH, NONE, "max_tokens"),
    "llamacpp": (COUNTED, HIGH, NONE, "max_tokens"),
    "vllm": (COUNTED, HIGH, NONE, "max_tokens"),
    "litellm": (COUNTED, HIGH, NONE, "max_tokens"),
}


@pytest.mark.parametrize("preset", DIALECTS)
async def test_each_provider_gets_the_fields_it_documents_and_no_others(server, http, preset):
    plain, high, none, longest = DIALECTS[preset]
    known = {
        "model": "m-1",
        "stream": True,
        "messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Hello"}],
        "tools": [
            {
                "type": "function",
                "function": {"name": "get_weather", "description": "Current weather for a city", "parameters": CITY},
            }
        ],
    }
    assert await body_of(server, http, asking(tools=[WEATHER]), preset=preset) == known | plain
    body = await body_of(server, http, asking(tools=[WEATHER], effort="high", max_output=500), preset=preset)
    assert body == known | plain | high | {longest: 500}
    assert await body_of(server, http, asking(tools=[WEATHER], effort="none"), preset=preset) == known | plain | none


async def test_a_question_without_tools_or_settings_is_as_short_as_it_can_be(server, http):
    request = Request(model=ModelInfo(id="m-1"), system="", turns=[user("Hello")])
    messages = [{"role": "user", "content": "Hello"}]
    body = await body_of(server, http, request, preset="openrouter")
    assert body == {"model": "m-1", "stream": True, **COUNTED, "messages": messages}
    body = await body_of(server, http, request, preset="groq")  # nobody knows whether this one thinks
    assert body == {"model": "m-1", "stream": True, **COUNTED, "messages": messages}


async def test_the_request_goes_to_the_right_address_with_the_key(server, http):
    server.will(sse(*C01))
    await ask(server, http, headers={"X-Team": "a"})
    assert (server.request.method, server.request.path) == ("POST", "/v1/chat/completions")
    assert server.request.headers["authorization"] == f"Bearer {KEY}"
    assert server.request.headers["x-team"] == "a"


async def test_a_level_the_model_does_not_know_is_left_out(server, http):
    """It would be refused, and then no level would be sent to this model again."""
    always = ModelInfo(id="m-1", reasoning=Reasoning(efforts=["low", "high"]))
    for model, effort in ((MODEL, "max"), (always, "none"), (always, None)):
        assert "reasoning_effort" not in await body_of(server, http, asking(model=model, effort=effort))
    for unknown in (ModelInfo(id="m-1"), ModelInfo(id="m-1", reasoning=Reasoning())):
        assert (await body_of(server, http, asking(model=unknown, effort="max")))["reasoning_effort"] == "max"


async def test_what_the_person_set_by_hand_goes_out_under_the_providers_name(server, http):
    params = {"temperature": 0.2, "seed": 7, "max_completion_tokens": 90, "stream": False, "model": "x", "messages": ""}
    body = await body_of(server, http, asking(params=params, max_output=500), preset="mistral")
    assert (body["temperature"], body["random_seed"], body["max_tokens"]) == (0.2, 7, 90)
    assert body.keys() == {
        "model",
        "stream",
        "messages",
        "temperature",
        "random_seed",
        "max_tokens",
        "prompt_cache_key",
    }
    assert (body["model"], body["stream"], len(body["messages"])) == ("m-1", True, 2)
    body = await body_of(
        server, http, asking(params=params | {"reasoning_effort": "low"}, effort="high"), preset="groq"
    )
    assert (body["seed"], body["max_completion_tokens"], body["reasoning_effort"]) == (7, 90, "low")


async def test_the_older_part_of_a_chat_stays_the_same_text(server, http):
    """That is what providers can reuse. Tools come in any order from their servers."""
    tools = [WEATHER, CLOCK]
    first = asking(user("Hello"), tools=tools)
    server.will(sse(*C05))
    events = await ask(server, http, first)
    second = asking(user("Hello"), answered(events, "a", "b"), tools=tools[::-1])
    await body_of(server, http, second)
    before, after = (received.body for received in server.received)
    assert after.startswith(before.removesuffix(b"]}"))
    assert [tool["function"]["name"] for tool in json.loads(after)["tools"]] == ["get_time", "get_weather"]


# ---- old turns ----

OLD_CALL = ToolCall("call_0123456789ab_1", "get_weather", {"city": "Zürich"})
OLD_STEPS = [
    Step("Let me check.", [OLD_CALL], [ToolOutcome(OLD_CALL.id, "get_weather", [Text("18 C")])]),
    Step("It is 18 C.", [], []),
]


async def test_an_answer_of_another_model_goes_out_as_text_and_calls(server, http):
    request = asking(user("Hello"), ReplyTurn(OLD_STEPS), user("Thanks"), tools=[WEATHER])
    assert await messages_of(server, http, request) == [
        {"role": "user", "content": "Hello"},
        {
            "role": "assistant",
            "content": "Let me check.",
            "tool_calls": [
                {
                    "id": OLD_CALL.id,
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": '{"city": "Zürich"}'},
                }
            ],
        },
        {"role": "tool", "tool_call_id": OLD_CALL.id, "content": "18 C"},
        {"role": "assistant", "content": "It is 18 C."},
        {"role": "user", "content": "Thanks"},
    ]


async def test_an_answer_that_was_stopped_before_its_first_word_is_left_out(server, http):
    request = asking(user("Hello"), ReplyTurn([Step("  ")]), user("Again"))
    assert await messages_of(server, http, request) == [{"role": "user", "content": "Hello\n\nAgain"}]


async def test_a_tool_that_said_nothing_is_said_to_have_said_nothing(server, http):
    steps = [Step("", [OLD_CALL], [ToolOutcome(OLD_CALL.id, "get_weather", [Text("")])])]
    messages = await messages_of(server, http, asking(user("Hello"), ReplyTurn(steps), tools=[WEATHER]))
    assert messages[1]["content"] is None
    assert messages[2]["content"] == "The tool gave no output."


@pytest.mark.parametrize(
    ("model", "tools", "quirks"),
    [
        (MODEL, [], {}),
        (ModelInfo(id="m-1", tools=False), [WEATHER], {}),
        (MODEL, [WEATHER], {"m-1": ["tools"]}),
    ],
)
async def test_old_calls_become_text_for_a_model_that_gets_no_tools(server, http, model, tools, quirks):
    """A server that is told of no tools may refuse a chat with calls in it."""
    request = asking(user("Hello"), ReplyTurn(OLD_STEPS), user("Thanks"), model=model, tools=tools)
    body = await body_of(server, http, request, quirks=quirks)
    assert "tools" not in body
    assert body["messages"][1:] == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": 'Let me check.\n\n[Used the tool get_weather with {"city": "Zürich"}]'},
        {"role": "user", "content": "[The tool get_weather answered]\n18 C"},
        {"role": "assistant", "content": "It is 18 C."},
        {"role": "user", "content": "Thanks"},
    ]


async def test_an_answer_that_only_exists_as_the_provider_wants_it_goes_back(server, http):
    steps = [Step("", [], [], {"message": {"role": "assistant", "content": "Hi", "reasoning": "Hm."}})]
    messages = await messages_of(server, http, asking(user("Hello"), ReplyTurn(steps), user("More")))
    assert messages[1] == {"role": "assistant", "content": "Hi", "reasoning": "Hm."}


async def test_deepseek_gets_reasoning_with_every_answer(server, http):
    """It refuses the whole chat when one is without. A space stands for the thinking of another model."""
    server.will(sse(*C10))
    own = answered(await ask(server, http))
    request = asking(user("Hello"), ReplyTurn(OLD_STEPS), user("More"), own, user("Thanks"), tools=[WEATHER])
    messages = await messages_of(server, http, request, preset="deepseek")
    answers = [message["reasoning_content"] for message in messages if message["role"] == "assistant"]
    assert answers == [" ", " ", "Think."]


async def test_moonshot_gets_reasoning_with_every_call(server, http):
    request = asking(user("Hello"), ReplyTurn(OLD_STEPS), user("Thanks"), tools=[WEATHER])
    messages = await messages_of(server, http, request, preset="moonshot")
    answers = [message.get("reasoning_content") for message in messages if message["role"] == "assistant"]
    assert answers == [" ", None]


async def test_mistral_gets_ids_in_its_own_form(server, http):
    calls = [ToolCall(f"toolu_01A09q90qw90lq917835lq{end}", "get_weather", {}) for end in "ab"]
    calls.append(ToolCall("aB3dE6gH9", "get_time", {}))
    step = Step("", calls, [ToolOutcome(call.id, call.name, [Text(call.id[-1])]) for call in calls])
    request = asking(user("Hello"), ReplyTurn([step]), tools=[WEATHER])
    _, answer, *results = await messages_of(server, http, request, preset="mistral")
    ids = [one["id"] for one in answer["tool_calls"]]
    assert all(re.fullmatch("[a-zA-Z0-9]{9}", one) for one in ids)
    assert len(set(ids)) == 3 and ids[2] == "aB3dE6gH9"
    assert [(result["tool_call_id"], result["content"]) for result in results] == list(zip(ids, "ab9", strict=True))
    assert answer.keys() == {"role", "content", "tool_calls"} and results[0].keys() == {
        "role",
        "content",
        "tool_call_id",
    }


async def test_mistral_gets_its_thinking_back_as_parts(server, http):
    assert await goes_back(server, http, C18, preset="mistral") == {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": [{"type": "text", "text": "Think."}]},
            {"type": "text", "text": "Hi there"},
        ],
    }


async def test_mistral_hears_that_a_reply_was_stopped_after_its_tools(server, http):
    """It takes no message of the person straight after the result of a tool."""
    request = asking(user("Hello"), ReplyTurn(OLD_STEPS[:1]), user("Thanks"), tools=[WEATHER])
    messages = await messages_of(server, http, request, preset="mistral")
    assert [message["role"] for message in messages] == ["user", "assistant", "tool", "assistant", "user"]
    assert messages[3]["content"] == "[This reply was stopped here.]"
    assert [message["role"] for message in await messages_of(server, http, request)][-2:] == ["tool", "user"]


async def test_a_signature_on_a_call_goes_back_with_it(server, http, every_way):
    message = await goes_back(server, http, C23)
    assert message["tool_calls"] == [
        {
            "id": "function-call-1",
            "type": "function",
            "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'},
            "extra_content": SIGNATURE,
        }
    ]


# ---- Claude through OpenRouter ----

MARK = {"cache_control": {"type": "ephemeral"}}


async def claude(server, http, *turns, **changes) -> list[dict]:
    request = asking(*turns, **{"model": CLAUDE, "tools": [WEATHER]} | changes)
    return (await body_of(server, http, request, preset="openrouter"))["messages"]


async def test_claude_is_told_where_its_cache_ends(server, http):
    turns = [user("Hello"), ReplyTurn(OLD_STEPS[1:]), user("More", PNG, "than this", PNG)]
    system, first, _, last = await claude(server, http, *turns)
    assert system["content"] == [{"type": "text", "text": "Be brief.", **MARK}]
    assert first["content"] == "Hello"
    assert last["content"] == [
        {"type": "text", "text": "More"},
        PNG_PART,
        {"type": "text", "text": "than this", **MARK},
        PNG_PART,
    ]
    *_, result = await claude(server, http, user("Hello"), ReplyTurn(OLD_STEPS[:1]))
    assert (result["role"], result["content"]) == ("tool", [{"type": "text", "text": "18 C", **MARK}])


@pytest.mark.parametrize(
    ("changes", "preset"),
    [
        ({"model": ModelInfo(id="google/gemini-helium")}, "openrouter"),  # finds its cache by itself
        ({"cache_key": ""}, "openrouter"),  # one question, nothing to come back to
        ({}, "custom"),
    ],
)
async def test_nobody_else_gets_marks_for_the_cache(server, http, changes, preset):
    body = await body_of(server, http, asking(**{"model": CLAUDE} | changes), preset=preset)
    assert "cache_control" not in json.dumps(body)


async def test_claudes_thinking_only_goes_back_behind_the_same_words(server, http):
    """It is signed together with all that stood before it. Elsewhere it would be refused."""
    server.will(sse(*C13))
    request = asking(model=CLAUDE, tools=[WEATHER, CLOCK])
    own = answered(await ask(server, http, request, preset="openrouter"))
    turns, same = [user("Hello"), own, user("More")], {"tools": [CLOCK, WEATHER]}
    assert (await claude(server, http, *turns, **same))[2]["reasoning_details"] == C13_DETAILS
    for change in ({"system": "Be kind."}, {"tools": [WEATHER]}, {"turns": [user("Hi"), *turns[1:]]}):
        message = (await claude(server, http, *turns, **same | change))[2]
        assert message["reasoning_details"] == [SEALED]  # this one is not from Claude
        assert message["tool_calls"][0]["id"] == "toolu_1"


async def test_what_claude_thinks_after_such_a_change_goes_back_again(server, http):
    server.will(sse(*C13))
    first = answered(await ask(server, http, asking(model=CLAUDE, tools=[WEATHER]), preset="openrouter"))
    changed = {"model": CLAUDE, "tools": [WEATHER], "system": "Be kind."}
    server.will(sse(*C13))
    second = answered(
        await ask(server, http, asking(user("Hello"), first, user("More"), **changed), preset="openrouter")
    )
    messages = await claude(server, http, user("Hello"), first, user("More"), second, user("Go on"), system="Be kind.")
    kept = [message["reasoning_details"] for message in messages if message["role"] == "assistant"]
    assert kept == [[SEALED], C13_DETAILS]


async def test_a_chat_goes_on_when_a_signature_is_not_accepted_any_more(server, http):
    """A router can pass the request to another company than the one that signed the thinking."""
    server.will(sse(*C13))
    own = answered(await ask(server, http, asking(tools=[WEATHER]), preset="openrouter"))
    server.will(refused("messages.1.content.0: Invalid `signature` in `thinking` block"), sse(*C01))
    events = await ask(server, http, asking(user("Hello"), own, tools=[WEATHER]), preset="openrouter")
    assert text_of(events) == "Hello there"
    first, second = (received.json["messages"][2] for received in server.received[1:])
    assert first.pop("reasoning_details") == C13_DETAILS
    assert first == second


async def test_a_picture_without_words_needs_no_mark(server, http):
    *_, last = await claude(server, http, user(PNG))
    assert last["content"] == [PNG_PART]


# ---- pictures and files ----


async def test_a_picture_goes_out_beside_the_text(server, http):
    [message] = await messages_of(server, http, asking(user(PNG, "What is this?")))
    assert message["content"] == [PNG_PART, {"type": "text", "text": "What is this?"}]


@pytest.mark.parametrize(("model", "quirks"), [(ModelInfo(id="m-1", images=False), {}), (MODEL, {"m-1": ["images"]})])
async def test_a_model_that_sees_nothing_is_told_about_the_picture(server, http, model, quirks):
    steps = [Step("", [OLD_CALL], [ToolOutcome(OLD_CALL.id, "get_weather", [Text("Look"), PNG])])]
    request = asking(user(PNG, "What is this?"), ReplyTurn(steps), model=model, tools=[WEATHER])
    first, _, result = await messages_of(server, http, request, quirks=quirks)
    assert first["content"] == "[a picture, which this model cannot see]\n\nWhat is this?"
    assert result["content"] == "Look\n\n[a picture, which this model cannot see]"


async def test_pictures_from_tools_follow_in_a_message_of_their_own(server, http):
    """The result of a tool can only be text there."""
    calls = [ToolCall("a", "look", {}), ToolCall("b", "get_time", {})]
    outcomes = [ToolOutcome("a", "look", [Text("A map"), PNG]), ToolOutcome("b", "get_time", [Text("14:02")])]
    request = asking(user("Hello"), ReplyTurn([Step("", calls, outcomes)]), user("And?"), tools=[WEATHER])
    messages = await messages_of(server, http, request)
    assert messages[2:] == [
        {"role": "tool", "tool_call_id": "a", "content": "A map\n\n[Its pictures are in the next message.]"},
        {"role": "tool", "tool_call_id": "b", "content": "14:02"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "[Pictures from the tool look]"},
                PNG_PART,
                {"type": "text", "text": "And?"},
            ],
        },
    ]
    messages = await messages_of(server, http, request, preset="mistral")
    assert messages[2]["content"] == [{"type": "text", "text": "A map"}, PNG_PART]
    assert [message["role"] for message in messages[3:]] == ["tool", "assistant", "user"]


@pytest.mark.parametrize(
    ("preset", "pdfs", "part"),
    [
        (
            "openrouter",
            True,
            {"type": "file", "file": {"filename": "report.pdf", "file_data": "data:application/pdf;base64,JVBERg=="}},
        ),
        ("mistral", True, {"type": "document_url", "document_url": "data:application/pdf;base64,JVBERg=="}),
        ("fireworks", True, None),
        ("openrouter", None, None),
        ("openrouter", False, None),
    ],
)
async def test_a_pdf_goes_out_as_a_file_or_as_its_text(server, http, preset, pdfs, part):
    request = asking(user(PDF, "Sum it up"), model=ModelInfo(id="m-1", pdfs=pdfs))
    [message] = await messages_of(server, http, request, preset=preset)
    question = {"type": "text", "text": "Sum it up"}
    assert message["content"] == ([part, question] if part else f"{PDF_TEXT}\n\nSum it up")


# ---- fields that a model refuses ----


def refused(message: str, param: str | None = None, code: str | None = None, status: int = 400) -> Answer:
    error = {"message": message, "type": "invalid_request_error", "param": param, "code": code}
    return reply({"error": error}, status)


def forbidden(*place) -> Answer:
    """How servers made with FastAPI refuse a field."""
    detail = {"type": "extra_forbidden", "loc": ["body", *place], "msg": "Extra inputs are not permitted", "input": 1}
    return reply({"detail": [detail]}, 422)


@pytest.mark.parametrize(
    ("answer", "changes", "preset", "quirk", "field"),
    [
        (
            refused("Unsupported parameter: 'temperature'", "temperature", "unsupported_parameter"),
            {"params": {"temperature": 0.7}},
            "custom",
            "temperature",
            "temperature",
        ),
        (forbidden("stream_options"), {}, "custom", "stream_options", "stream_options"),
        (forbidden("random_seed"), {"params": {"seed": 1}}, "mistral", "seed", "random_seed"),
        (
            refused("Unsupported parameter: 'max_tokens' is not supported with this model."),
            {"max_output": 9},
            "custom",
            "max_output",
            "max_tokens",
        ),
        (
            refused("reasoning_effort is not supported by this model"),
            {"effort": "low"},
            "llamacpp",
            "reasoning",
            "reasoning_effort",
        ),
        (refused('"gemma" does not support tools'), {"tools": [WEATHER]}, "custom", "tools", "tools"),
        (forbidden("reasoning_format"), {}, "groq", "reasoning_format", "reasoning_format"),
        (forbidden("session_id"), {}, "openrouter", "session_id", "session_id"),
    ],
)
async def test_a_refused_field_is_left_out_and_remembered(server, http, answer, changes, preset, quirk, field):
    server.will(answer, sse(*C01))
    events = await ask(server, http, asking(**changes), preset=preset)
    assert events[:2] == [Learned(quirk), TextDelta("Hello")]
    first, second = (received.json for received in server.received)
    assert first.keys() - second.keys() == {field}
    assert (await body_of(server, http, asking(**changes), preset=preset, quirks={"m-1": [quirk]})) == second


@pytest.mark.parametrize(
    ("answer", "changes", "preset", "field"),
    [
        (
            refused("Unsupported value: 'temperature' does not support 0.7.", "temperature", "unsupported_value"),
            {"params": {"temperature": 0.7}},
            "custom",
            "temperature",
        ),
        (
            refused('reasoning_effort "low" is not supported by the chat template, supported levels: high'),
            {"effort": "low"},
            "llamacpp",
            "reasoning_effort",
        ),
        (
            refused("No endpoints found that can handle the requested parameters.", status=404),
            {"tools": [WEATHER]},
            "openrouter",
            "provider",
        ),
    ],
)
async def test_a_refused_value_is_left_out_this_time_only(server, http, answer, changes, preset, field):
    """Else a level the person picks later would never be sent, and nobody would say so."""
    server.will(answer, sse(*C01))
    events = await ask(server, http, asking(**changes), preset=preset)
    assert events[0] == TextDelta("Hello")
    first, second = (received.json for received in server.received)
    assert first.keys() - second.keys() == {field}


@pytest.mark.parametrize("effort", ["high", None])
async def test_openais_newer_models_get_tools_here_without_thinking(server, http, effort):
    """They refuse the two together also when no level is sent, and only take "none"."""
    text = "Function tools with reasoning_effort are not supported for gpt-5.6-sol in /v1/chat/completions."
    server.will(refused(text, "reasoning_effort"), sse(*C01))
    events = await ask(server, http, asking(tools=[WEATHER], effort=effort))
    assert events[:2] == [Learned("tools_or_thinking"), TextDelta("Hello")]
    assert (server.received[1].json["reasoning_effort"], len(server.received[1].json["tools"])) == ("none", 1)
    quirks = {"m-1": ["tools_or_thinking"]}
    body = await body_of(server, http, asking(tools=[WEATHER], effort=effort), quirks=quirks)
    assert body == server.received[1].json
    assert (await body_of(server, http, asking(effort="high"), quirks=quirks))["reasoning_effort"] == "high"


async def test_a_model_that_takes_no_tools_here_at_all_says_so(server, http):
    text = "Function tools with reasoning_effort are not supported for gpt-6.2-sol. Use /v1/responses instead."
    no_none = "Unsupported value: 'reasoning_effort' does not support 'none' with this model."
    both = refused(text, "reasoning_effort")
    server.will(both, refused(no_none, "reasoning_effort", "unsupported_value"), both)
    [error] = await ask(server, http, asking(tools=[WEATHER], effort="high"))
    assert (error.kind, error.detail, len(server.received)) == ("unsupported_parameter", text, 3)


async def test_a_refused_picture_becomes_a_note(server, http):
    hint = "image input is not supported - hint: if this is unexpected, you may need to provide the mmproj"
    server.will(refused(hint, status=500), sse(*C01))
    events = await ask(server, http, asking(user(PNG, "What is this?")))
    assert events[0] == TextDelta("Hello")  # and nothing is remembered: the server can be started with it next time
    assert server.received[1].json["messages"][1]["content"].startswith("[a picture, which this model cannot see]")


async def test_a_refused_system_message_moves_into_the_first_question(server, http):
    answer = refused("'messages[0].role' does not support 'system'.", "messages[0].role", "unsupported_value")
    server.will(answer, sse(*C01))
    events = await ask(server, http, asking(user(PNG, "What is this?")))
    assert events[0] == Learned("system")
    question = [{"type": "text", "text": "Be brief."}, PNG_PART, {"type": "text", "text": "What is this?"}]
    assert server.received[1].json["messages"] == [{"role": "user", "content": question}]


async def test_one_tool_that_is_refused_does_not_cost_the_others(server, http):
    """Without this check, one odd tool of an MCP server would switch off all tools for good."""
    words = "Invalid schema for function 'draw': regex lookahead is not supported"
    server.will(refused(words, "tools[3].function.parameters", "invalid_function_parameters"))
    [error] = await ask(server, http, asking(tools=[WEATHER]))
    assert "draw" in error.detail
    assert len(server.received) == 1


async def test_a_field_we_did_not_send_is_not_our_problem_to_solve(server, http):
    server.will(refused("Unsupported parameter: 'logprobs'", "logprobs", "unsupported_parameter"))
    [error] = await ask(server, http)
    assert error.kind == "unsupported_parameter"


async def test_after_three_refused_fields_the_fourth_is_shown(server, http):
    params = {name: 1 for name in "abcd"}
    server.will(*[refused(f"Unsupported parameter: '{name}'", name, "unsupported_parameter") for name in "abcd"])
    [error] = await ask(server, http, asking(params=params))
    assert (error.kind, len(server.received)) == ("unsupported_parameter", 4)


async def test_reasoning_that_a_model_refused_is_not_sent_in_old_answers_either(server, http):
    server.will(sse(*C10))
    turns = [user("Hello"), answered(await ask(server, http)), user("More")]
    quirks = {"m-1": ["reasoning"]}
    body = await body_of(server, http, asking(*turns, effort="high"), quirks=quirks)
    assert "reasoning" not in json.dumps(body)
    messages = await messages_of(server, http, asking(*turns, effort="high"), quirks=quirks, preset="deepseek")
    assert messages[1]["reasoning_content"] == " "  # this one insists on the field


async def test_what_one_model_refused_is_still_sent_to_another(server, http):
    body = await body_of(server, http, asking(params={"top_k": 1}), quirks={"m-2": ["top_k"], "m-1": []})
    assert body["top_k"] == 1


# ---- tools ----


def test_a_schema_that_every_provider_takes_stays_as_it_is():
    schema = {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "pattern": "^a+$", "description": "A regex"},
            "propertyNames": {"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
            "$id": {"$ref": "#/$defs/Id"},
        },
        "required": ["pattern"],
        "$defs": {"Id": {"type": "integer"}},
    }
    assert tool_schema(schema) == schema


@pytest.mark.parametrize(
    ("schema", "sent"),
    [
        ({}, {"type": "object", "properties": {}}),
        ({"type": "object", "properties": None}, {"type": "object", "properties": {}}),
        (
            {"$schema": "x", "$id": "y", "type": "object", "properties": {}, "additionalProperties": False},
            {"type": "object", "properties": {}},
        ),
        (
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "pattern": "^(?!x)", "minLength": 1},
                    "tags": {
                        "type": "object",
                        "propertyNames": {"pattern": "a"},
                        "additionalProperties": {"type": "string"},
                    },
                    "self": {"allOf": [{"$ref": "#/definitions/A"}], "description": "Again"},
                    "any": True,
                },
            },
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "tags": {"type": "object", "additionalProperties": {"type": "string"}},
                    "self": {"$ref": "#/definitions/A", "description": "Again"},
                    "any": True,
                },
            },
        ),
        (
            {
                "type": "object",
                "properties": {"a": {"type": "string"}},
                "required": ["a"],
                "oneOf": [{"properties": {"a": {}, "b": {"type": "integer"}}, "required": ["b"]}, {"required": ["a"]}],
            },
            {
                "type": "object",
                "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
                "required": ["a"],
            },
        ),
        (
            {"$ref": "#/$defs/Args", "$defs": {"Args": {"type": "object", "properties": {"a": {"type": "string"}}}}},
            {
                "type": "object",
                "properties": {"a": {"type": "string"}},
                "$defs": {"Args": {"type": "object", "properties": {"a": {"type": "string"}}}},
            },
        ),
    ],
)
def test_what_some_providers_refuse_in_a_schema_is_taken_out(schema, sent):
    assert tool_schema(schema) == sent


# ---- models and embeddings ----


async def test_the_list_of_models_is_the_one_of_the_provider(server, http):
    server.will(reply({"object": "list", "data": [{"id": "m-1", "object": "model"}]}))
    assert [model.id for model in await Adapter().models(http, server.target())] == ["m-1"]


async def test_vectors_come_in_the_order_of_the_texts(server, http):
    rows = [{"index": 1, "embedding": [0.0011, 0.0042]}, {"index": 0, "embedding": [0.0023, -0.0093]}]
    server.will(reply({"object": "list", "data": rows, "model": "e-1"}))
    vectors = await Adapter().embed(http, server.target(), "e-1", ["first", "second"])
    assert vectors == [[0.0023, -0.0093], [0.0011, 0.0042]]
    assert server.request.path == "/v1/embeddings"
    assert server.request.json == {"model": "e-1", "input": ["first", "second"]}


async def test_many_texts_are_sent_in_groups(server, http):
    """Some providers refuse more than 96 at once."""
    texts = [str(number) for number in range(100)]
    for group in (texts[:96], texts[96:]):
        server.will(reply({"data": [{"index": place, "embedding": [float(one)]} for place, one in enumerate(group)]}))
    vectors = await Adapter().embed(http, server.target(), "e-1", texts)
    assert vectors == [[float(number)] for number in range(100)]


async def test_no_texts_need_no_request(server, http):
    assert await Adapter().embed(http, server.target(), "e-1", []) == []
    assert server.received == []


@pytest.mark.parametrize("answer", [{"data": [{"index": 0, "embedding": [1.0]}]}, {"data": None}, {}, []])
async def test_a_missing_vector_is_an_error(server, http, answer):
    server.will(reply(answer))
    [error] = await collect(_embedding(http, server.target()))
    assert (error.kind, error.message) == (
        "bad_response",
        "Testhost did not give a vector for every text. Pick another model for this.",
    )


async def _embedding(http, target):
    yield await Adapter().embed(http, target, "e-1", ["first", "second"])
