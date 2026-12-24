"""Responses: what goes out to OpenAI, Azure, xAI and Perplexity, and what comes back."""

import asyncio
import json

import pytest

from app.providers.base import (
    Done,
    Image,
    ImageMade,
    Learned,
    ModelInfo,
    Pdf,
    ProviderSearch,
    Reasoning,
    ReplyTurn,
    Request,
    Source,
    Sources,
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
from app.providers.openai_responses import Adapter
from app.providers.profiles import ResponsesProfile, chat_profile, responses_profile
from tests.providers.wire import KEY, NOTHING, Answer, calls_of, collect, event, reasoning_of, reply, sse, text_of

MODEL = ModelInfo(
    id="gpt-6.2-sol", images=True, pdfs=True, reasoning=Reasoning(efforts=["low", "high"], can_turn_off=True)
)
PLAIN = ModelInfo(id="gpt-4.1")
CITY = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
WEATHER = ToolSpec("get_weather", "Current weather for a city", CITY)
CLOCK = ToolSpec("get_time", "The time of day", {})
PNG = Image(b"\x89PNG", "image/png")
PNG_PART = {"type": "input_image", "image_url": "data:image/png;base64,iVBORw=="}
PDF = Pdf(b"%PDF", "report.pdf", "Sales went up.")

# ---- streams: the cases R01 to R07 of the research notes ----


def frame(kind: str, **more) -> bytes:
    """One event the way OpenAI sends it, with the type twice."""
    return event({"type": f"response.{kind}", **more, "sequence_number": 1}, f"response.{kind}")


def text(delta: str, place: int = 0) -> bytes:
    return frame("output_text.delta", item_id="msg_1", output_index=place, content_index=0, delta=delta, logprobs=[])


def added(place: int, item: dict | None) -> bytes:
    return frame("output_item.added", output_index=place, item=item)


def done(place: int, item: dict) -> bytes:
    return frame("output_item.done", output_index=place, item=item)


def ended(kind: str = "completed", **response) -> bytes:
    known = {"id": "resp_1", "object": "response", "status": kind, "output": [], "usage": None}
    return frame(kind, response=known | response)


def thought(encrypted: str | None = "gAAA", *summary: str) -> dict:
    parts = [{"type": "summary_text", "text": part} for part in summary]
    return {"id": "rs_1", "type": "reasoning", "summary": parts} | (
        {"encrypted_content": encrypted} if encrypted else {}
    )


def message(words: str, *annotations: dict) -> dict:
    content = [{"type": "output_text", "text": words, "annotations": list(annotations)}]
    known = {"id": "msg_1", "type": "message", "status": "completed", "role": "assistant", "phase": "final_answer"}
    return known | {"content": content}


def call(letter: str, arguments: str, status: str = "completed", **more) -> dict:
    known = {"id": f"fc_{letter}", "type": "function_call", "status": status, "arguments": arguments}
    return known | {"call_id": f"call_{letter}", "name": "get_weather"} | more


R01_THOUGHT, R01_MESSAGE = thought("gAAA", "First.", "Second."), message("Hi")
R01_USAGE = {
    "input_tokens": 37,
    "input_tokens_details": {"cached_tokens": 12},
    "output_tokens": 11,
    "output_tokens_details": {"reasoning_tokens": 5},
    "total_tokens": 48,
}
R01 = [
    frame("created", response={"id": "resp_1", "status": "in_progress", "output": [], "usage": None}),
    added(0, thought(None)),
    frame("reasoning_summary_part.added", output_index=0, summary_index=0, part={"type": "summary_text", "text": ""}),
    frame("reasoning_summary_text.delta", item_id="rs_1", output_index=0, summary_index=0, delta="First."),
    frame("reasoning_summary_text.delta", item_id="rs_1", output_index=0, summary_index=1, delta="Second."),
    done(0, R01_THOUGHT),
    added(1, R01_MESSAGE | {"status": "in_progress", "content": []}),
    text("Hi", 1),
    done(1, R01_MESSAGE),
    ended(usage=R01_USAGE),
]


def piece(place: int, delta: str) -> bytes:
    return frame("function_call_arguments.delta", item_id="fc", output_index=place, delta=delta)


R02 = [
    added(0, call("a", "", "in_progress")),
    added(1, call("b", "", "in_progress")),
    piece(1, '{"city":'),
    piece(0, '{"city":"Paris"}'),
    piece(1, '"Rome"}'),
    done(0, call("a", '{"city":"Paris"}')),
    done(1, call("b", '{"city":"Rome"}')),
    ended(usage={"input_tokens": 20, "output_tokens": 9, "total_tokens": 29}),
]
BROKE = "The server had an error while processing your request."
R03 = [text("Hel"), event({"type": "error", "code": "server_error", "message": BROKE, "param": None}, "error")]
R04 = [ended("failed", error={"code": "rate_limit_exceeded", "message": "Rate limit reached"})]
R05 = [
    text("Hel"),
    ended(
        "incomplete",
        incomplete_details={"reason": "max_output_tokens"},
        usage={"input_tokens": 5, "output_tokens": 3, "total_tokens": 8},
    ),
]
R06 = [
    {"type": "response.output_item.added", "output_index": 0, "item": None},
    {"type": "response.reasoning_text.delta", "item_id": "rs_1", "output_index": 0, "content_index": 0, "delta": "Hm."},
    {"type": "response.output_text.delta", "item_id": "msg_1", "output_index": 3, "content_index": 0, "delta": "Hi"},
    {"type": "response.brand_new_event", "payload": {}},
    {"type": "response.done", "response": {"id": "resp_1", "status": "completed"}},
]
SHORT = [text("Hi"), done(0, message("Hi")), ended()]

# ---- asking ----


def user(*blocks) -> UserTurn:
    return UserTurn([Text(block) if isinstance(block, str) else block for block in blocks])


def asking(*turns, **changes) -> Request:
    known = {"model": MODEL, "system": "Be brief.", "turns": list(turns) or [user("Hello")], "cache_key": "chat-1"}
    return Request(**known | changes)


async def ask(server, http, request: Request | None = None, preset: str = "openai", **target) -> list:
    return await collect(Adapter().stream(http, server.target(preset=preset, **target), request or asking()))


async def body_of(server, http, request: Request, **target) -> dict:
    """What the server gets to read."""
    server.will(sse(*SHORT))
    assert text_of(await ask(server, http, request, **target)) == "Hi"
    return server.received[-1].json


async def input_of(server, http, request: Request, **target) -> list[dict]:
    return (await body_of(server, http, request, **target))["input"]


def answered(events: list, *results: str) -> ReplyTurn:
    """The answer as the chat remembers it. Postgres sorts the keys of what it stores."""
    calls = [ToolCall(call.id, call.name, call.input) for call in calls_of(events)]
    outcomes = [ToolOutcome(call.id, call.name, [Text(result)]) for call, result in zip(calls, results, strict=False)]
    replay = json.loads(json.dumps(events[-1].replay, sort_keys=True))
    return ReplyTurn([Step(text_of(events), calls, outcomes, replay)])


def said(role: str, words: str) -> dict:
    content = [{"type": "input_text", "text": words}] if role == "user" else words
    return {"type": "message", "role": role, "content": content}


# ---- what comes back ----


async def test_thinking_in_two_parts_and_an_answer_are_shown(server, http, every_way):
    server.will(sse(*R01))
    events = await ask(server, http)
    assert reasoning_of(events) == "First.\n\nSecond."
    assert events[-3:-1] == [TextDelta("Hi"), Usage(input=37, output=11, cached=12, reasoning=5)]
    assert events[-1] == Done("stop", {"items": [R01_THOUGHT, R01_MESSAGE], "alone": False})


async def test_two_calls_whose_pieces_are_mixed_stay_apart(server, http, every_way):
    server.will(sse(*R02))
    events = await ask(server, http)
    assert events[:-1] == [
        ToolCallStarted("call_a", "get_weather"),
        ToolCallStarted("call_b", "get_weather"),
        ToolCallReady("call_a", "get_weather", {"city": "Paris"}),
        ToolCallReady("call_b", "get_weather", {"city": "Rome"}),
        Usage(input=20, output=9),
    ]
    assert events[-1].reason == "tools"


@pytest.mark.parametrize(
    ("stream", "words", "kind", "detail"),
    [
        (R03, "Hel", "overloaded", BROKE),
        (R04, "", "rate_limit", "Rate limit reached"),
        ([text("Hel")], "Hel", "interrupted", ""),
        ([text("Hel"), "[DONE]"], "Hel", "interrupted", ""),
        ([event("Something broke", "error")], "", "overloaded", "Something broke"),
        ([{"error": {"message": "Out of memory", "code": 500}}], "", "overloaded", "Out of memory"),
        # Perplexity has the error beside the response.
        ([frame("failed", error={"message": "Upstream failed"})], "", "overloaded", "Upstream failed"),
        ([ended("failed", error=None)], "", "overloaded", ""),
        ([frame("done", response={"status": "failed", "error": {"message": "No"}})], "", "overloaded", "No"),
    ],
)
async def test_an_answer_that_breaks_off_keeps_its_text_and_says_why(
    server, http, every_way, stream, words, kind, detail
):
    server.will(sse(*stream))
    *events, error = await ask(server, http)
    assert text_of(events) == words
    assert (error.kind, error.detail) == (kind, detail)


async def test_nothing_at_all_is_said_in_plain_words(server, http):
    server.will(sse())
    [error] = await ask(server, http)
    assert error.message == "Testhost sent nothing back. Try again."


@pytest.mark.parametrize(
    ("why", "reason"),
    [
        ({"reason": "max_output_tokens"}, "length"),
        ({"reason": "content_filter"}, "filtered"),
        ({"reason": "reasoning_deadline_exceeded"}, "length"),
        (None, "length"),
    ],
)
async def test_an_answer_that_was_cut_off_says_so_and_runs_no_call(server, http, every_way, why, reason):
    server.will(
        sse(*R05[:1], done(1, call("a", '{"city":"Par', "incomplete")), ended("incomplete", incomplete_details=why))
    )
    events = await ask(server, http)
    assert events == [TextDelta("Hel"), ToolCallStarted("call_a", "get_weather"), Done(reason, None)]


async def test_the_tokens_of_an_answer_that_was_cut_off_count(server, http, every_way):
    server.will(sse(*R05))
    assert await ask(server, http) == [TextDelta("Hel"), Usage(input=5, output=3), Done("length", None)]


async def test_a_smaller_server_may_leave_out_most_of_it(server, http, every_way):
    server.will(sse(*R06))
    events = await ask(server, http)
    assert (reasoning_of(events), text_of(events), events[-1]) == ("Hm.", "Hi", Done("stop", None))


async def test_the_same_thinking_in_two_forms_is_shown_once(server, http):
    pieces = [
        frame(f"{kind}.delta", output_index=0, delta="Hm.") for kind in ("reasoning_summary_text", "reasoning_text")
    ]
    server.will(sse(*pieces, *SHORT))
    assert reasoning_of(await ask(server, http)) == "Hm."


async def test_items_that_are_only_told_at_the_end_are_not_lost(server, http):
    output = [thought("gAAA", "Hm."), message("Hi"), call("a", '{"city":"Rome"}')]
    server.will(sse(text("Hi", 1), ended(output=output)), sse(ended(output=output)))
    for _ in range(2):
        events = await ask(server, http)
        assert (reasoning_of(events), text_of(events)) == ("Hm.", "Hi")
        assert calls_of(events) == [ToolCallReady("call_a", "get_weather", {"city": "Rome"})]
        assert events[-1] == Done("tools", {"items": output, "alone": False})


async def test_an_answer_in_one_piece_is_read_like_a_stream(server, http):
    whole = {"object": "response", "status": "completed", "error": None, "output": [message("Hi")], "usage": R01_USAGE}
    server.will(reply(whole))
    events = await ask(server, http)
    assert (text_of(events), events[-1].reason) == ("Hi", "stop")


async def test_a_refusal_is_shown_and_named(server, http, every_way):
    sorry = message("") | {"content": [{"type": "refusal", "refusal": "I can't help with that."}]}
    pieces = [frame("refusal.delta", output_index=0, delta=part) for part in ("I can't help", " with that.")]
    server.will(sse(*pieces, done(0, sorry), ended()), sse(ended(output=[sorry])))
    for _ in range(2):
        events = await ask(server, http)
        assert (text_of(events), events[-1]) == ("I can't help with that.", Done("refusal", None))


@pytest.mark.parametrize(("arguments", "broken"), [("", None), ("{}", None), ('{"city": Rome}', '{"city": Rome}')])
async def test_arguments_that_are_missing_or_broken_go_back_repaired(server, http, arguments, broken):
    server.will(sse(done(0, call("a", arguments)), ended()))
    events = await ask(server, http)
    assert calls_of(events) == [ToolCallReady("call_a", "get_weather", {}, broken=broken)]
    items = await input_of(server, http, asking(user("Hello"), answered(events, "18 C")))
    assert items[1] == call("a", "{}")


async def test_a_picture_the_model_made_arrives(server, http):
    made = {"id": "ig_1", "type": "image_generation_call", "status": "completed", "result": "iVBORw=="}
    failed = {"id": "ig_2", "type": "image_generation_call", "status": "failed", "result": None}
    server.will(sse(done(0, made), done(1, made | {"output_format": "webp"}), done(2, failed), ended()))
    events = await ask(server, http)
    assert events[:-1] == [ImageMade(b"\x89PNG", "image/png"), ImageMade(b"\x89PNG", "image/webp")]


async def test_stopping_hangs_up_at_the_provider(server, http):
    server.will(sse(text("Hi"), asyncio.Event()))
    stream = Adapter().stream(http, server.target(preset="openai"), asking())
    assert await anext(stream) == TextDelta("Hi")
    await stream.aclose()
    await asyncio.wait_for(server.left.wait(), 1)


async def test_the_next_reply_uses_the_same_connection(server, http, no_waiting):
    server.will(sse(*SHORT), sse(*SHORT), NOTHING, sse(*SHORT))
    for _ in range(3):
        assert text_of(await ask(server, http)) == "Hi"
    assert server.connections == 2  # one was dropped, and nobody noticed


# ---- searching the web ----


def cited(url: str, title: str = "") -> dict:
    return {"type": "url_citation", "start_index": 0, "end_index": 2, "url": url, "title": title}


async def test_a_search_of_the_provider_is_shown_with_its_sources(server, http, every_way):
    search = {"id": "ws_1", "type": "web_search_call", "status": "completed"}
    query = {"action": {"type": "search", "query": "weather paris", "queries": ["weather paris"]}}
    page = {"id": "ws_2", "action": {"type": "open_page", "url": "https://a.example/"}}
    note = cited("https://a.example/", "A")
    server.will(
        sse(
            added(0, search | {"status": "in_progress"}),
            frame("web_search_call.searching", output_index=0, item_id="ws_1"),
            done(0, search | query),
            done(1, search | page),
            text("Hi", 2),
            frame("output_text.annotation.added", output_index=2, annotation_index=0, annotation=note),
            frame("output_text.annotation.added", output_index=2, annotation_index=1, annotation=None),
            done(2, message("Hi", note, cited("https://b.example/"))),
            ended(),
        )
    )
    events = await ask(server, http, asking(web_search=True))
    assert events[:-1] == [
        ProviderSearch("ws_1", ""),
        ProviderSearch("ws_1", "weather paris", done=True),
        ProviderSearch("ws_2", "https://a.example/", done=True),
        TextDelta("Hi"),
        Sources([Source("https://a.example/", "A")]),
        Sources([Source("https://b.example/", "")]),
    ]


async def test_the_searches_of_perplexity_are_shown_once(server, http, every_way):
    results = [{"id": 1, "url": "https://a.example/", "title": "A", "snippet": "Sunny"}]
    server.will(
        sse(
            frame("reasoning.started", thought="Hm"),
            frame("reasoning.search_queries", queries=["weather paris", "paris"]),
            frame("reasoning.search_results", results=results),
            done(0, {"type": "search_results", "queries": ["weather paris", "paris"], "results": results}),
            done(1, {"type": "search_results", "queries": ["rome"], "results": results}),
            text("Hi", 2),
            done(2, message("Hi")),
            ended(usage={"input_tokens": 1, "output_tokens": 2, "cost": {"currency": "USD", "total_cost": 0.006}}),
        )
    )
    events = await ask(server, http, asking(web_search=True), preset="perplexity")
    assert events[:-1] == [
        ProviderSearch("search_0", "weather paris, paris"),
        ProviderSearch("search_0", "weather paris, paris", done=True),
        Sources([Source("https://a.example/", "A")]),
        ProviderSearch("search_1", "rome"),
        ProviderSearch("search_1", "rome", done=True),
        TextDelta("Hi"),
        Usage(input=1, output=2, cost=0.006),
    ]


async def test_xai_says_the_price_in_a_unit_of_its_own(server, http, every_way):
    server.will(
        sse(text("Hi"), done(0, message("Hi")), ended(usage={"input_tokens": 1, "cost_in_usd_ticks": 37_756_000}))
    )
    events = await ask(server, http, preset="xai")
    assert [event for event in events if isinstance(event, Usage)] == [Usage(input=1, cost=0.0037756)]


# ---- what goes out ----

FUNCTION = {
    "type": "function",
    "name": "get_weather",
    "description": "Current weather for a city",
    "parameters": CITY,
    "strict": False,
}
SEARCH = {"type": "web_search"}
HERE = {"user_location": {"type": "approximate"}}
INCLUDE = {"include": ["reasoning.encrypted_content"]}
SUMMARY = {"reasoning": {"summary": "auto"}}
NEAR = {"prompt_cache_key": "chat-1"}


@pytest.mark.parametrize(
    ("preset", "known", "high", "off"),
    [
        (
            "openai",
            {"instructions": "Be brief.", **INCLUDE, **NEAR, **SUMMARY},
            {"effort": "high", "summary": "auto"},
            {"effort": "none"},
        ),
        (
            "azure",
            {"instructions": "Be brief.", **INCLUDE, **NEAR, **SUMMARY},
            {"effort": "high", "summary": "auto"},
            {"effort": "none"},
        ),
        ("xai", {**INCLUDE, **NEAR}, {"effort": "high"}, {"effort": "none"}),
        ("perplexity", {"instructions": "Be brief."}, {"effort": "high"}, {"effort": "none"}),
    ],
)
async def test_each_provider_gets_the_fields_it_documents_and_no_others(server, http, preset, known, high, off):
    system = [said("system", "Be brief.")] if preset == "xai" else []
    known |= {"model": "gpt-6.2-sol", "stream": True, "store": False, "tools": [FUNCTION]}
    known |= {"input": [*system, said("user", "Hello")]}
    assert await body_of(server, http, asking(tools=[WEATHER]), preset=preset) == known
    body = await body_of(server, http, asking(tools=[WEATHER], effort="high", max_output=500), preset=preset)
    assert body == known | {"reasoning": high, "max_output_tokens": 500}
    assert await body_of(server, http, asking(tools=[WEATHER], effort="none"), preset=preset) == known | {
        "reasoning": off
    }


async def test_a_question_without_tools_or_settings_is_as_short_as_it_can_be(server, http):
    request = Request(model=PLAIN, system="", turns=[user("Hello")])
    assert await body_of(server, http, request) == {
        "model": "gpt-4.1",
        "stream": True,
        "store": False,
        "input": [said("user", "Hello")],
    }


async def test_the_request_goes_to_the_right_address_with_the_key(server, http):
    server.will(sse(*SHORT))
    await ask(server, http, headers={"OpenAI-Project": "p"})
    assert (server.request.method, server.request.path) == ("POST", "/v1/responses")
    assert server.request.headers["authorization"] == f"Bearer {KEY}"
    assert server.request.headers["openai-project"] == "p"


@pytest.mark.parametrize(
    ("preset", "tools"),
    [
        ("openai", [FUNCTION, SEARCH | HERE]),
        ("perplexity", [FUNCTION, SEARCH]),
        ("xai", [SEARCH]),  # takes either its own tools or ours
    ],
)
async def test_the_provider_searches_when_it_is_asked_to(server, http, preset, tools):
    body = await body_of(server, http, asking(tools=[WEATHER], web_search=True), preset=preset)
    assert body["tools"] == tools


async def test_a_level_the_model_does_not_know_is_left_out(server, http):
    assert (await body_of(server, http, asking(effort="max")))["reasoning"] == {"summary": "auto"}
    always = ModelInfo(id="m", reasoning=Reasoning(efforts=["low"]))
    assert (await body_of(server, http, asking(model=always, effort="none")))["reasoning"] == {"summary": "auto"}
    # Of the name of a deployment nobody knows more than the person who picks a level for it.
    body = await body_of(server, http, asking(model=PLAIN, effort="max"), preset="azure")
    assert body["reasoning"] == {"effort": "max", "summary": "auto"}


async def test_what_the_person_set_by_hand_goes_out_under_the_providers_name(server, http):
    params = {
        "temperature": 0.2,
        "top_p": None,
        "max_tokens": 90,
        "reasoning_effort": "low",
        "store": True,
        "input": "",
    }
    body = await body_of(server, http, asking(params=params, effort="high", max_output=500))
    assert (body["temperature"], body["max_output_tokens"], body["store"]) == (0.2, 90, False)
    assert body["reasoning"] == {"effort": "low", "summary": "auto"}
    assert body["input"] == [said("user", "Hello")]
    assert "top_p" not in body


async def test_the_older_part_of_a_chat_stays_the_same_text(server, http):
    server.will(sse(*R02))
    events = await ask(server, http, asking(tools=[WEATHER, CLOCK]))
    await body_of(server, http, asking(user("Hello"), answered(events, "a", "b"), tools=[CLOCK, WEATHER]))
    before, after = (received.body for received in server.received)
    assert after.startswith(before.removesuffix(b"]}"))
    assert [tool["name"] for tool in json.loads(after)["tools"]] == ["get_time", "get_weather"]
    assert json.loads(after)["tools"][0]["parameters"] == {"type": "object", "properties": {}}


# ---- old turns ----

OLD_CALL = ToolCall("call_0123456789ab_1", "get_weather", {"city": "Zürich"})
OLD_STEPS = [
    Step("Let me check.", [OLD_CALL], [ToolOutcome(OLD_CALL.id, "get_weather", [Text("18 C")])]),
    Step("It is 18 C."),
]


def result(call_id: str, output) -> dict:
    return {"type": "function_call_output", "call_id": call_id, "output": output}


async def test_an_answer_of_another_model_goes_out_as_text_and_calls(server, http):
    turns = [user("Hello"), ReplyTurn(OLD_STEPS), user("Thanks"), ReplyTurn([Step("  ")]), user("Again")]
    assert await input_of(server, http, asking(*turns)) == [
        said("user", "Hello"),
        said("assistant", "Let me check."),
        {
            "type": "function_call",
            "call_id": OLD_CALL.id,
            "name": "get_weather",
            "arguments": '{"city": "Zürich"}',
        },
        result(OLD_CALL.id, "18 C"),
        said("assistant", "It is 18 C."),
        said("user", "Thanks"),
        said("user", "Again"),
    ]


async def test_an_answer_goes_back_item_by_item_as_it_came(server, http):
    """Also the fields nobody here knows. Only `created_by` is not taken back."""
    items = [thought("gAAA", "Hm."), message("Let me check.") | {"new": [1]}, call("a", '{ "city": "Paris" }')]
    server.will(sse(*[done(place, item | {"created_by": "x"}) for place, item in enumerate(items)], ended()))
    events = await ask(server, http)
    turns = [user("Hello"), answered(events, "18 C"), user("Thanks")]
    kept = [said("user", "Hello"), *items, result("call_a", "18 C"), said("user", "Thanks")]
    assert await input_of(server, http, asking(*turns)) == kept
    assert await input_of(server, http, asking(*turns), preset="xai") == [said("system", "Be brief."), *kept]


async def test_a_call_without_a_result_stays_away_with_the_thinking_before_it(server, http):
    server.will(sse(done(0, thought()), done(1, call("a", "{}")), ended()))
    [step] = answered(await ask(server, http)).steps
    step.outcomes = []
    turns = [user("Hello"), ReplyTurn([step]), user("Again")]
    assert await input_of(server, http, asking(*turns)) == [said("user", "Hello"), said("user", "Again")]


async def test_thinking_the_provider_cannot_read_stays_away_with_its_ids(server, http):
    server.will(sse(done(0, thought(None)), done(1, call("a", "{}")), ended()))
    turns = [user("Hello"), answered(await ask(server, http), "18 C")]
    items = await input_of(server, http, asking(*turns))
    without_id = {name: value for name, value in call("a", "{}").items() if name != "id"}
    assert items == [said("user", "Hello"), without_id, result("call_a", "18 C")]


async def test_a_model_that_takes_no_level_still_gets_its_thinking_back(server, http):
    server.will(sse(*R01))
    turns = [user("Hello"), answered(await ask(server, http)), user("More")]
    body = await body_of(server, http, asking(*turns, effort="high"), quirks={"gpt-6.2-sol": ["reasoning"]})
    assert "reasoning" not in body
    assert body["input"][1] == R01_THOUGHT


UNREADABLE = (
    "The encrypted content gAAA... could not be verified. Reason: Encrypted content organization_id did not match."
)


async def test_a_chat_goes_on_after_the_account_was_changed(server, http):
    """The thinking was encrypted for the old account. What is made from then on goes back again."""
    server.will(sse(*R01))
    old = answered(await ask(server, http))
    error = {"message": UNREADABLE, "type": "invalid_request_error", "param": None, "code": "invalid_encrypted_content"}
    server.will(reply({"error": error}, 400), sse(*R01))
    turns = [user("Hello"), old, user("More")]
    events = await ask(server, http, asking(*turns))
    assert text_of(events) == "Hi" and events[-1].replay["alone"]
    refused, second = (received.json["input"] for received in server.received[1:])
    assert [item["type"] for item in refused] == ["message", "reasoning", "message", "message"]
    assert [item["type"] for item in second] == ["message", "message", "message"]
    assert "id" not in second[1]
    items = await input_of(server, http, asking(*turns, answered(events), user("Go on")))
    assert items[:3] == second
    assert items[3:5] == [R01_THOUGHT, R01_MESSAGE]


async def test_a_refusal_for_another_reason_is_shown_at_once(server, http):
    server.will(sse(*R01))
    turns = [user("Hello"), answered(await ask(server, http)), user("More")]
    server.will(reply({"error": {"message": "Bad input", "type": "invalid_request_error"}}, 400))
    [error] = await ask(server, http, asking(*turns))
    assert (error.kind, error.detail, len(server.received)) == ("invalid_request", "Bad input", 2)


async def test_perplexity_gets_only_the_items_and_fields_it_knows(server, http):
    signed = call("a", '{"city":"Paris"}', thought_signature="EpcC")
    items = [thought(), {"type": "search_results", "results": []}, message("Let me check."), signed]
    server.will(sse(*[done(place, item) for place, item in enumerate(items)], ended()))
    events = await ask(server, http, preset="perplexity")
    turns = [user("Hello"), answered(events, "18 C")]
    assert await input_of(server, http, asking(*turns), preset="perplexity") == [
        said("user", "Hello"),
        said("assistant", "Let me check."),
        {
            "type": "function_call",
            "call_id": "call_a",
            "name": "get_weather",
            "arguments": '{"city":"Paris"}',
            "thought_signature": "EpcC",
        },
        result("call_a", "18 C"),
    ]


# ---- pictures and files ----


async def test_pictures_and_pdfs_go_out_beside_the_text(server, http):
    file = {"type": "input_file", "filename": "report.pdf", "file_data": "data:application/pdf;base64,JVBERg=="}
    question = {"type": "input_text", "text": "Compare"}
    [item] = await input_of(server, http, asking(user(PNG, PDF, "Compare")))
    assert item["content"] == [PNG_PART, file, question]
    as_text = {"type": "input_text", "text": '<file name="report.pdf">\nSales went up.\n</file>'}
    [item] = await input_of(server, http, asking(user(PNG, PDF, "Compare")), preset="perplexity")
    assert item["content"] == [PNG_PART, as_text, question]


async def test_a_model_that_sees_nothing_is_told_about_the_picture(server, http):
    [item] = await input_of(server, http, asking(user(PNG), model=ModelInfo(id="m", images=False)))
    assert item["content"] == [{"type": "input_text", "text": "[a picture, which this model cannot see]"}]


async def test_pictures_from_tools_go_into_the_result_or_follow_it(server, http):
    calls = [ToolCall("a", "look", {}), ToolCall("b", "wait", {})]
    outcomes = [ToolOutcome("a", "look", [Text("A map"), PNG]), ToolOutcome("b", "wait", [])]
    request = asking(user("Hello"), ReplyTurn([Step("", calls, outcomes)]))
    nothing = result("b", "The tool gave no output.")
    items = await input_of(server, http, request)
    assert items[3:] == [result("a", [{"type": "input_text", "text": "A map"}, PNG_PART]), nothing]
    items = await input_of(server, http, request, preset="perplexity")
    about = {"type": "input_text", "text": "[Pictures from the tool look]"}
    assert items[3:] == [
        result("a", "A map\n\n[Its pictures are in the next message.]"),
        nothing,
        {"type": "message", "role": "user", "content": [about, PNG_PART]},
    ]


# ---- fields that a model refuses ----


def refused(message: str, param: str | None = None, code: str | None = "unsupported_parameter") -> Answer:
    error = {"message": message, "type": "invalid_request_error", "param": param, "code": code}
    return reply({"error": error}, 400)


@pytest.mark.parametrize(
    ("answer", "changes", "quirk", "before", "after"),
    [
        (
            refused("Unsupported parameter: 'temperature' is not supported with this model.", "temperature"),
            {"params": {"temperature": 0.5}},
            "temperature",
            {"temperature": 0.5},
            {},
        ),
        (
            refused("Your organization must be verified to generate reasoning summaries.", None, None),
            {"effort": "high"},
            "summary",
            {"reasoning": {"effort": "high", "summary": "auto"}},
            {"reasoning": {"effort": "high"}},
        ),
        (
            refused("Unsupported parameter: 'reasoning.summary'", "reasoning.summary"),
            {},
            "summary",
            SUMMARY,
            {},
        ),
        (
            refused("Unsupported parameter: 'reasoning.effort' is not supported with this model.", "reasoning.effort"),
            {"effort": "high"},
            "reasoning",
            {"reasoning": {"effort": "high", "summary": "auto"}},
            {},
        ),
        (refused("Encrypted content is not supported.", None, None), {}, "include", INCLUDE, {}),
        (
            refused("Unsupported parameter: 'max_output_tokens'", "max_output_tokens"),
            {"max_output": 9},
            "max_output",
            {"max_output_tokens": 9},
            {},
        ),
        (
            refused("Hosted tool 'web_search' is not supported with this model.", "tools", None),
            {"tools": [WEATHER], "web_search": True},
            "web_search",
            {"tools": [FUNCTION, SEARCH | HERE]},
            {"tools": [FUNCTION]},
        ),
        (
            refused("Unsupported parameter: 'tools' is not supported with this model.", "tools"),
            {"tools": [WEATHER]},
            "tools",
            {"tools": [FUNCTION]},
            {},
        ),
        (
            refused("Unsupported parameter: 'instructions'", "instructions"),
            {},
            "system",
            {"instructions": "Be brief.", "input": [said("user", "Hello")]},
            {"input": [said("system", "Be brief."), said("user", "Hello")]},
        ),
    ],
)
async def test_a_refused_field_is_left_out_and_remembered(server, http, answer, changes, quirk, before, after):
    server.will(answer, sse(*SHORT))
    events = await ask(server, http, asking(**changes))
    assert events[:2] == [Learned(quirk), TextDelta("Hi")]
    first, second = (received.json for received in server.received)
    assert {name: value for name, value in first.items() if second.get(name) != value} == before
    assert {name: value for name, value in second.items() if first.get(name) != value} == after
    assert await body_of(server, http, asking(**changes), quirks={"gpt-6.2-sol": [quirk]}) == second


async def test_a_level_that_was_refused_is_not_remembered(server, http):
    """The person can pick another one, and that has to be sent."""
    text = "Unsupported value: 'minimal' is not supported with this model. Supported values are: 'low' and 'high'."
    server.will(refused(text, "reasoning.effort", "unsupported_value"), sse(*SHORT))
    events = await ask(server, http, asking(params={"reasoning_effort": "minimal"}))
    assert events[0] == TextDelta("Hi")
    assert "reasoning" in server.received[0].json and "reasoning" not in server.received[1].json


async def test_a_refused_picture_becomes_a_note(server, http):
    place = "input[0].content[0].image_url"
    server.will(refused(f"Invalid '{place}'. This model does not support image inputs.", place, None), sse(*SHORT))
    events = await ask(server, http, asking(user(PNG, "What is this?")))
    assert events[0] == Learned("images")
    [item] = server.received[1].json["input"]
    assert item["content"][0]["text"] == "[a picture, which this model cannot see]"


@pytest.mark.parametrize(
    "answer",
    [
        refused("Unsupported parameter: 'logprobs'", "logprobs"),
        refused("Invalid schema for function 'draw': lookahead is not supported", "tools[3].parameters", None),
        refused("Unsupported parameter: 'tools'", "tools"),  # there were none
        refused("Unsupported value: 'input[0]'", "input[0]"),
    ],
)
async def test_a_refusal_that_leaving_out_would_not_help_is_shown(server, http, answer):
    server.will(answer)
    [error] = await ask(server, http)
    assert (error.kind, len(server.received)) == ("unsupported_parameter", 1)


# ---- models and embeddings ----


async def test_the_list_of_models_is_the_one_of_the_provider(server, http):
    server.will(reply({"object": "list", "data": [{"id": "gpt-6.2-sol", "object": "model"}]}))
    assert [model.id for model in await Adapter().models(http, server.target(preset="openai"))] == ["gpt-6.2-sol"]


async def test_vectors_come_as_numbers_also_when_they_are_sent_as_bytes(server, http):
    server.will(reply({"data": [{"index": 0, "embedding": [0.5, -1.0]}]}))
    assert await Adapter().embed(http, server.target(preset="openai"), "e-1", ["a"]) == [[0.5, -1.0]]
    server.will(reply({"data": [{"index": 1, "embedding": "AQ=="}, {"index": 0, "embedding": "f4A="}]}))
    assert await Adapter().embed(http, server.target(preset="perplexity"), "e-1", ["a", "b"]) == [
        [127.0, -128.0],
        [1.0],
    ]
    assert server.received[-1].json == {"model": "e-1", "encoding_format": "base64_int8", "input": ["a", "b"]}


async def test_no_texts_need_no_request(server, http):
    assert await Adapter().embed(http, server.target(preset="perplexity"), "e-1", []) == []
    assert server.received == []


def test_a_provider_nobody_described_gets_the_plain_form():
    assert chat_profile("mistral").short_ids
    assert chat_profile("a-new-one") == chat_profile("custom")
    assert responses_profile("perplexity").items_go_back is False
    assert responses_profile("a-new-one") == ResponsesProfile()
