"""Gemini over the Interactions API: what goes out, what comes back, and what has to go back exactly as it came."""

import asyncio
import base64
import json

import pytest

from app.providers.base import (
    Drawing,
    Image,
    ImageMade,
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
    Text,
    TextDelta,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    ToolOutcome,
    ToolSpec,
    Usage,
    UserTurn,
    WrittenDown,
)
from app.providers.gemini import Adapter
from tests.providers.wire import KEY, Answer, calls_of, collect, event, reasoning_of, reply, sse, text_of

HELIUM = ModelInfo(
    id="gemini-helium",
    images=True,
    pdfs=True,
    reasoning=Reasoning(efforts=["minimal", "low", "medium", "high", "xhigh"], default="high"),
)
CARBON = ModelInfo(id="gemini-4-carbon", reasoning=Reasoning(efforts=["low", "medium", "high"], default="medium"))
FLASH = ModelInfo(id="gemini-2.5-flash", reasoning=Reasoning(can_turn_off=True))
UNKNOWN = ModelInfo(id="gemini-next")
WEATHER = ToolSpec(
    "get_weather",
    "Current weather for a city",
    {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object", "properties": {"city": {}}},
)
CLOCK = ToolSpec("get_time", "The time of day", {"type": "object"})
PNG = Image(b"\x89PNG", "image/png")
PICTURE = {"type": "image", "mime_type": "image/png", "data": "iVBORw=="}

# ---- streams, as Google sends them ----

INTERACTIONS = "/v1/interactions"
DONE = event("[DONE]")
CREATED = {
    "event_type": "interaction.created",
    "interaction": {"id": "v1_abc", "status": "in_progress", "model": "gemini-helium"},
}


def stream(*frames, **more) -> Answer:
    """Every event carries its type as its name, too."""
    return sse(*[event(frame, frame["event_type"]) if isinstance(frame, dict) else frame for frame in frames], **more)


def piece(delta: dict, index: int = 0) -> dict:
    return {"event_type": "step.delta", "index": index, "delta": delta}


def words(text: str) -> dict:
    return {"type": "text", "text": text}


def step(index: int, *deltas: dict, **content) -> list[dict]:
    """A whole step: its beginning, the deltas and its end."""
    return [
        {"event_type": "step.start", "index": index, "step": content},
        *[piece(delta, index) for delta in deltas],
        {"event_type": "step.stop", "index": index},
    ]


def said(index: int, *texts: str) -> list[dict]:
    return step(index, *[words(text) for text in texts], type="model_output")


def thought(index: int, summary: str, signature: str) -> list[dict]:
    signed = {"type": "thought_signature", "signature": signature}
    return step(index, {"type": "thought_summary", "content": words(summary)}, signed, type="thought")


def call(index: int, call_id: str, name: str, *pieces: str) -> list[dict]:
    deltas = [{"type": "arguments_delta", "arguments": text} for text in pieces]
    return step(index, *deltas, type="function_call", id=call_id, name=name, arguments={})


def end(status: str = "completed", **more) -> dict:
    return {"event_type": "interaction.completed", "interaction": {"id": "v1_abc", "status": status, **more}}


# The cases G01 to G04 of the research notes.
COUNTED = {
    "total_input_tokens": 50,
    "total_output_tokens": 30,
    "total_thought_tokens": 20,
    "total_cached_tokens": 0,
    "total_tokens": 100,
}
G01 = [
    CREATED,
    *thought(0, "Checking", "EpcC"),
    *call(1, "fc_1", "get_weather", '{"city":"Paris"}'),
    *call(2, "fc_2", "get_weather", '{"city":"Rome"}'),
    end("requires_action", usage=COUNTED),
    DONE,
]
G02 = [piece(words("Hel")), piece(words("lo")), end(), DONE]
G03 = [
    piece(words("Hel")),
    {"event_type": "error", "error": {"code": "resource_exhausted", "message": "quota exceeded"}},
]
G04 = [piece(words("Hel")), end("incomplete"), DONE]


def refused(message: str, status: int = 400, name: str = "INVALID_ARGUMENT", **more) -> Answer:
    return reply({"error": {"code": status, "message": message, "status": name} | more}, status)


# ---- asking ----


def user(*blocks) -> UserTurn:
    return UserTurn([Text(block) if isinstance(block, str) else block for block in blocks])


def asking(*turns, **changes) -> Request:
    known = {"model": HELIUM, "system": "Be brief.", "turns": list(turns) or [user("Hello")], "cache_key": "chat"}
    return Request(**known | changes)


async def ask(server, http, request: Request | None = None, base: str = "", **target) -> list:
    return await collect(Adapter().stream(http, server.target(base, **target), request or asking()))


async def body_of(server, http, request: Request, **target) -> dict:
    """What the server gets to read."""
    server.will(stream(*G02))
    assert text_of(await ask(server, http, request, **target)) == "Hello"
    return server.received[-1].json


def answered(events: list, *results: str) -> ReplyTurn:
    """The answer as the chat remembers it. Postgres sorts the keys of what it stores."""
    calls = [ToolCall(call.id, call.name, call.input) for call in calls_of(events)]
    outcomes = [ToolOutcome(call.id, call.name, [Text(result)]) for call, result in zip(calls, results, strict=True)]
    stored = json.loads(json.dumps(events[-1].replay, sort_keys=True))
    return ReplyTurn([Step(text_of(events), calls, outcomes, stored)])


async def sent_back(server, http, events: list, *results: str) -> list[dict]:
    """The steps Google gets to see of an answer when the chat goes on."""
    turns = [user("Hello"), answered(events, *results), user("More")]
    return (await body_of(server, http, asking(*turns)))["input"][1:-1]


# ---- what comes back ----


async def test_thinking_and_two_calls_arrive_in_order(server, http, every_way):
    server.will(stream(*G01))
    *events, done = await ask(server, http)
    assert events == [
        ReasoningDelta("Checking", 0),
        ToolCallStarted("fc_1", "get_weather"),
        ToolCallStarted("fc_2", "get_weather"),
        ToolCallReady("fc_1", "get_weather", {"city": "Paris"}),
        ToolCallReady("fc_2", "get_weather", {"city": "Rome"}),
        Usage(input=50, output=50, reasoning=20),
    ]
    assert done.reason == "tools"


async def test_text_arrives_also_when_its_beginning_was_left_out(server, http, every_way):
    server.will(stream(*G02))
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hel"), TextDelta("lo"), Usage()]
    assert events[-1].reason == "stop"
    assert await sent_back(server, http, events) == [{"type": "model_output", "content": [words("Hello")]}]


async def test_a_text_can_begin_with_a_part_that_has_no_text_yet(server, http):
    empty = {"type": "model_output", "content": [{"type": "text"}]}
    server.will(stream(*step(0, words("Hel"), {"type": "text"}, words("lo"), **empty), end()))
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hel"), TextDelta("lo"), Usage()]
    assert await sent_back(server, http, events) == [{"type": "model_output", "content": [words("Hello")]}]


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("too_many_requests", "rate_limit"),
        ("invalid_argument", "invalid_request"),
        ("UNAUTHENTICATED", "bad_key"),
        ("permission_denied", "no_permission"),
        ("not_found", "unknown_model"),
        ("unavailable", "overloaded"),
        ("something_new", "overloaded"),
    ],
)
async def test_an_error_in_a_stream_names_its_status_in_words(server, http, code, kind):
    error = {"code": code, "message": "Not now."}
    server.will(stream({"event_type": "error", "error": error}), stream(end("failed", error=error)))
    for _ in range(2):
        (refusal,) = await ask(server, http)
        assert (refusal.kind, refusal.detail) == (kind, "Not now.")


async def test_an_error_in_the_middle_keeps_the_text_before_it(server, http, every_way):
    server.will(stream(*G03))
    *events, error = await ask(server, http)
    assert text_of(events) == "Hel"
    assert (error.kind, error.detail) == ("rate_limit", "quota exceeded")


@pytest.mark.parametrize("status", ["incomplete", "budget_exceeded"])
async def test_an_answer_that_was_cut_off_says_so(server, http, every_way, status):
    server.will(stream(*G04[:1], end(status), DONE))
    events = await ask(server, http)
    assert text_of(events) == "Hel" and events[-1].reason == "length"


async def test_events_and_steps_nobody_knows_do_no_harm_and_go_back(server, http, every_way):
    server.will(
        stream(
            {"event_type": "brand.new", "x": 1},
            CREATED,
            {"event_type": "interaction.status_update", "interaction_id": "v1_abc", "status": "in_progress"},
            *step(0, {"type": "processing_call", "id": "p1", "signature": "Sg"}, type="processing_call", id=""),
            *step(1, {"type": "brand_new_delta", "y": 2}, words("Hi"), type="model_output", z=3),
            {"event_type": "step.stop", "index": 9},
            end(),
            DONE,
        )
    )
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hi"), Usage()]
    assert await sent_back(server, http, events) == [
        {"type": "processing_call", "id": "p1", "signature": "Sg"},
        {"type": "model_output", "z": 3, "content": [words("Hi")]},
    ]


async def test_the_question_is_not_taken_for_the_answer_when_google_repeats_it(server, http):
    repeated = [
        *step(0, type="user_input", content=[words("Hello")]),
        *step(1, words("And more"), type="user_input"),
    ]
    server.will(stream(*repeated, *said(2, "Hi"), end()))
    events = await ask(server, http)
    assert text_of(events) == "Hi"
    assert await sent_back(server, http, events) == [{"type": "model_output", "content": [words("Hi")]}]


async def test_paragraphs_of_thinking_stay_apart(server, http):
    server.will(stream(*thought(0, "One.", "A"), *thought(1, "Two.", "B"), *said(2, "Hi"), end()))
    assert reasoning_of(await ask(server, http)) == "One.\n\nTwo."


async def test_a_picture_in_a_thought_is_kept_and_not_shown(server, http):
    drawn = {"type": "thought_summary", "content": PICTURE}
    server.will(stream(*step(0, drawn, type="thought", signature="A"), *said(1, "Hi"), end()))
    events = await ask(server, http)
    assert events[:-1] == [TextDelta("Hi"), Usage()]
    assert (await sent_back(server, http, events))[0]["summary"] == [PICTURE]


async def test_arguments_can_be_there_from_the_beginning_or_not_at_all(server, http):
    whole = {"type": "function_call", "id": "a", "name": "get_weather", "arguments": {"city": "Paris"}}
    bare = {"type": "function_call", "id": "b", "name": "get_time"}
    server.will(stream(*step(0, **whole), *step(1, **bare), end("requires_action")))
    events = await ask(server, http)
    assert calls_of(events) == [
        ToolCallReady("a", "get_weather", {"city": "Paris"}),
        ToolCallReady("b", "get_time", {}),
    ]


@pytest.mark.parametrize("written", ['{"city": "Paris", "unit": celsius}', '["Paris"]'])
async def test_arguments_that_are_no_json_object_are_handed_over_as_they_are(server, http, every_way, written):
    server.will(stream(*call(0, "fc_1", "get_weather", written[:8], written[8:]), end("requires_action")))
    events = await ask(server, http)
    assert calls_of(events) == [ToolCallReady("fc_1", "get_weather", {}, written)]
    assert (await sent_back(server, http, events, "Not run"))[0]["arguments"] == {}


async def test_calls_run_also_when_google_says_the_answer_is_complete(server, http):
    server.will(stream(*G01[:-2], end("completed")))
    events = await ask(server, http)
    assert len(calls_of(events)) == 2 and events[-1].reason == "tools"


async def test_calls_without_an_id_are_told_apart(server, http):
    server.will(stream(*call(0, "", "get_time", "{}"), *call(1, "", "get_time", "{}"), end("requires_action")))
    events = await ask(server, http)
    one, other = (call.id for call in calls_of(events))
    assert one and other and one != other
    back = await sent_back(server, http, events, "10:00", "10:01")
    assert [part.get("id") or part["call_id"] for part in back] == [one, other, one, other]


async def test_a_call_in_an_answer_that_was_cut_off_never_runs(server, http):
    server.will(
        stream(
            *thought(0, "Two files.", "A"),
            *said(1, "First one."),
            *thought(2, "Now the call.", "B"),
            *call(3, "fc_1", "write_file", "{}"),
            *call(4, "fc_2", "write_file", '{"text":"half a sen')[:-1],
            end("incomplete"),
        )
    )
    events = await ask(server, http)
    assert calls_of(events) == [] and events[-1].reason == "length"
    assert await sent_back(server, http, events) == [
        {"type": "thought", "summary": [words("Two files.")], "signature": "A"},
        {"type": "model_output", "content": [words("First one.")]},
    ]


async def test_an_answer_cut_off_before_its_first_word_leaves_nothing_to_send_back(server, http):
    server.will(stream(*thought(0, "Hm.", "A"), end("incomplete")))
    events = await ask(server, http)
    assert await sent_back(server, http, events) == []


@pytest.mark.parametrize("status", ["failed", "cancelled"])
async def test_an_answer_that_failed_is_an_error_with_googles_own_words(server, http, status):
    broken = {"usage": COUNTED, "errors": [{"code": "internal", "message": "It broke."}]}
    server.will(stream(*said(0, "Hel"), end(status, **broken)))
    *events, error = await ask(server, http)
    assert events == [TextDelta("Hel"), Usage(input=50, output=50, reasoning=20)], "it is paid for all the same"
    assert isinstance(error, ProviderError) and (error.kind, error.detail) == ("overloaded", "It broke.")


async def test_all_tokens_are_counted_once(server, http):
    usage = {
        "total_input_tokens": 100,
        "total_cached_tokens": 40,
        "total_tool_use_tokens": 7,
        "total_output_tokens": 5,
        "total_thought_tokens": 3,
    }
    server.will(stream(*said(0, "Hi"), end(usage=usage)))
    assert (await ask(server, http))[-2] == Usage(input=107, output=8, cached=40, reasoning=3)


async def test_pictures_are_handed_over_and_go_back(server, http, every_way):
    server.will(stream(*step(0, PICTURE, words("A cat."), type="model_output"), end()))
    events = await ask(server, http)
    assert events[:-2] == [ImageMade(b"\x89PNG", "image/png"), TextDelta("A cat.")]
    assert await sent_back(server, http, events) == [{"type": "model_output", "content": [PICTURE, words("A cat.")]}]


async def test_an_answer_in_one_piece_is_an_answer_too(server, http):
    cited = {"type": "url_citation", "url": "https://a.example/1", "title": "One"}
    steps = [
        {"type": "user_input", "content": [words("Hello")]},
        {"type": "thought", "signature": "EpcC", "summary": [words("Checking")]},
        {"type": "model_output", "content": [words("Let me check.") | {"annotations": [cited]}]},
        {"type": "function_call", "id": "fc_1", "name": "get_weather", "arguments": {"city": "Paris"}},
    ]
    server.will(reply({"id": "v1_abc", "status": "requires_action", "steps": steps, "usage": COUNTED}))
    events = await ask(server, http)
    assert reasoning_of(events) == "Checking" and text_of(events) == "Let me check."
    assert Sources([Source("https://a.example/1", "One")]) in events
    assert calls_of(events) == [ToolCallReady("fc_1", "get_weather", {"city": "Paris"})]
    assert events[-2] == Usage(input=50, output=50, reasoning=20)
    assert (await sent_back(server, http, events, "18 C"))[:-1] == steps[1:]


# ---- connections that end too early ----


@pytest.mark.parametrize("how", ["clean", "cut", "reset"])
async def test_a_stream_without_its_end_is_interrupted_and_runs_no_tool(server, http, every_way, how):
    half = b'event: interaction.completed\ndata: {"event_type":"interaction.comp'
    server.will(stream(*said(0, "Let me check."), *G01[4:-2], half, end=how))
    *events, error = await ask(server, http)
    assert text_of(events) == "Let me check." and calls_of(events) == []
    assert error.kind == "interrupted" and "Testhost" in error.message


async def test_a_stream_with_nothing_in_it_says_so(server, http):
    server.will(stream())
    (error,) = await ask(server, http)
    assert error.kind == "interrupted" and "nothing" in error.message


async def test_stopping_hangs_up(server, http):
    server.will(stream(piece(words("Hel")), server.left))
    events = Adapter().stream(http, server.target(""), asking())
    assert await anext(events) == TextDelta("Hel")
    await events.aclose()
    async with asyncio.timeout(0.1):
        await server.left.wait()


async def test_the_connection_is_used_again(server, http):
    server.will(stream(*G02), stream(*G02))
    await ask(server, http)
    await ask(server, http)
    assert server.connections == 1


# ---- answers in several parts ----

FIRST_PART = [
    CREATED,
    *thought(0, "A long one.", "A"),
    *said(1, "Once upon"),
    end("requires_continuation", continuation_token="tok_1", usage={"total_input_tokens": 9, "total_output_tokens": 2}),
    DONE,
]


async def test_a_long_answer_goes_on_with_its_token(server, http, every_way):
    counted = {"total_input_tokens": 11, "total_output_tokens": 3, "total_cached_tokens": 8}
    server.will(stream(*FIRST_PART), stream(CREATED, *said(0, " a time."), end(usage=counted), DONE))
    events = await ask(server, http)
    assert text_of(events) == "Once upon a time."
    assert events[-2] == Usage(input=20, output=5, cached=8) and events[-1].reason == "stop"
    first, second = (received.json for received in server.received)
    assert second == first | {"continuation_token": "tok_1"}
    assert await sent_back(server, http, events) == [
        {"type": "thought", "summary": [words("A long one.")], "signature": "A"},
        {"type": "model_output", "content": [words("Once upon")]},
        {"type": "model_output", "content": [words(" a time.")]},
    ]


async def test_an_answer_that_reached_its_limit_does_not_go_on(server, http):
    server.will(stream(*said(0, "Once upon"), end("incomplete", continuation_token="tok_1")))
    events = await ask(server, http)
    assert text_of(events) == "Once upon" and events[-1].reason == "length"


async def test_an_answer_that_does_not_get_on_ends(server, http):
    server.on(INTERACTIONS, stream(*FIRST_PART))
    events = await ask(server, http)
    assert events[-1].reason == "length" and len(server.received) == 2


async def test_the_first_part_stays_when_the_second_breaks_off(server, http):
    server.will(stream(*FIRST_PART), stream(CREATED, *said(0, " a ti")[:-1]))
    *events, error = await ask(server, http)
    assert text_of(events) == "Once upon a ti" and error.kind == "interrupted"
    assert Usage(input=9, output=2) in events, "it is paid for all the same"


# ---- the request ----


async def test_a_request_holds_what_google_needs_and_nothing_to_be_safe(server, http):
    body = await body_of(server, http, asking(model=UNKNOWN))
    assert body == {
        "model": "gemini-next",
        "stream": True,
        "store": False,
        "system_instruction": "Be brief.",
        "input": [{"type": "user_input", "content": [words("Hello")]}],
    }
    sent = server.request
    assert (sent.method, sent.path) == ("POST", INTERACTIONS)
    assert sent.headers["x-goog-api-key"] == KEY and "authorization" not in sent.headers
    assert sent.headers["accept"] == "text/event-stream" and KEY not in sent.path
    assert sent.headers["api-revision"] == "2026-05-20"


@pytest.mark.parametrize("base", ["", "/", "/v1", "/v1beta", "/v1beta/", "/google", "/google/v1beta"])
async def test_the_address_works_with_and_without_its_version(server, http, base):
    await body_of(server, http, asking(), base=base)
    server.will(reply({"models": []}))
    await Adapter().models(http, server.target(base))
    before = "/google" if "google" in base else ""
    assert [sent.path for sent in server.received] == [before + INTERACTIONS, before + "/v1beta/models?pageSize=1000"]


async def test_headers_of_the_person_win_and_no_key_is_no_header(server, http):
    await body_of(server, http, asking(), headers={"X-Goog-Api-Key": "other"})
    await body_of(server, http, asking(), key="", headers={"Authorization": "Bearer x"})
    one, other = (received.headers for received in server.received)
    assert one["x-goog-api-key"] == "other"
    assert "x-goog-api-key" not in other and other["authorization"] == "Bearer x"


async def test_no_system_prompt_is_no_field(server, http):
    assert "system_instruction" not in await body_of(server, http, asking(system=""))


async def test_pictures_and_pdfs_go_out_as_bare_base64_and_a_pdf_keeps_its_name(server, http):
    body = await body_of(server, http, asking(user(PNG, Pdf(b"%PDF", "report.pdf", "Words"), "What is this?")))
    picture, name, pdf, question = body["input"][0]["content"]
    assert picture == PICTURE and question == words("What is this?")
    assert name["type"] == "text" and "report.pdf" in name["text"]
    assert pdf == {
        "type": "document",
        "mime_type": "application/pdf",
        "data": base64.b64encode(b"%PDF").decode(),
    }


async def test_a_model_that_cannot_see_gets_words_instead(server, http):
    blind = ModelInfo(id="m", images=False)
    body = await body_of(server, http, asking(user(PNG, Pdf(b"%PDF", "report.pdf", "Words"), "Hi"), model=blind))
    picture, pdf, question = (part["text"] for part in body["input"][0]["content"])
    assert "picture" in picture and "report.pdf" in pdf and "Words" in pdf and question == "Hi"


async def test_empty_text_is_never_sent(server, http):
    empty = ReplyTurn([Step("\n")])
    body = await body_of(server, http, asking(user("Hello"), empty, user("", "Still there?"), user(" ")))
    assert body["input"] == [
        {"type": "user_input", "content": [words("Hello")]},
        {"type": "user_input", "content": [words("Still there?")]},
    ]


@pytest.mark.parametrize(
    ("model", "effort", "config"),
    [
        (HELIUM, None, {"thinking_summaries": "auto"}),
        (HELIUM, "xhigh", {"thinking_level": "xhigh", "thinking_summaries": "auto"}),
        (HELIUM, "none", {"thinking_level": "minimal"}),
        (CARBON, "none", {"thinking_level": "low"}),
        (CARBON, "xhigh", {"thinking_summaries": "auto"}),
        (FLASH, "none", {"thinking_level": "minimal"}),
        (FLASH, "on", {"thinking_summaries": "auto"}),
        (UNKNOWN, "low", {"thinking_level": "low", "thinking_summaries": "auto"}),
        (UNKNOWN, "none", {"thinking_level": "minimal"}),
    ],
)
async def test_the_level_of_thinking_is_one_the_model_knows(server, http, model, effort, config):
    body = await body_of(server, http, asking(model=model, effort=effort))
    assert body["generation_config"] == config


async def test_what_the_person_set_goes_along_except_what_gemini_no_longer_takes(server, http):
    params = {"temperature": 0.5, "top_p": 0.9, "top_k": 4, "seed": 7, "thinking_level": "low"}
    body = await body_of(server, http, asking(params=params, max_output=700))
    assert body["generation_config"] == {
        "seed": 7,
        "thinking_level": "low",
        "max_output_tokens": 700,
        "thinking_summaries": "auto",
    }


async def test_tools_are_sorted_and_go_out_as_they_are(server, http):
    one = await body_of(server, http, asking(tools=[WEATHER, CLOCK]))
    other = await body_of(server, http, asking(tools=[CLOCK, WEATHER], web_search=True))
    assert one["tools"] == [
        {"type": "function", "name": "get_time", "description": "The time of day", "parameters": {"type": "object"}},
        {"type": "function", "name": "get_weather", "description": WEATHER.description, "parameters": WEATHER.schema},
    ]
    assert other["tools"] == [*one["tools"], {"type": "google_search"}]


# ---- what goes back ----


async def test_an_answer_goes_back_exactly_with_its_results_behind_it(server, http):
    strange = {"type": "function_call", "id": "fc_1", "name": "get_weather", "new_field": {"b": 1, "a": 2}}
    written = {"type": "arguments_delta", "arguments": '{"unit":"C","city":"Paris"}', "signature": "Sg"}
    server.will(stream(*thought(0, "Checking", "EpcC"), *step(1, written, **strange), end("requires_action")))
    events = await ask(server, http, asking(tools=[WEATHER]))
    expected = [
        {"type": "thought", "summary": [words("Checking")], "signature": "EpcC"},
        strange | {"signature": "Sg", "arguments": {"unit": "C", "city": "Paris"}},
        {"type": "function_result", "call_id": "fc_1", "name": "get_weather", "result": "18 C"},
    ]
    assert json.dumps(await sent_back(server, http, events, "18 C")) == json.dumps(expected)


async def test_an_answer_goes_back_also_when_the_chat_around_it_changed(server, http):
    """Google asks for its steps back unchanged and refuses a call without the thought it came with."""
    server.will(stream(*G01))
    before = answered(await ask(server, http, asking(tools=[WEATHER])), "18 C", "21 C")
    body = await body_of(server, http, asking(user("Edited"), before, system="Be long.", tools=[CLOCK]))
    assert body["input"][1]["signature"] == "EpcC"


BAD_SIGNATURE = refused("Thought signature is not valid.")


async def test_a_refused_signature_costs_one_more_request_and_is_remembered(server, http):
    server.will(stream(*G01))
    before = answered(await ask(server, http), "18 C", "21 C")
    turns = [user("Weather?"), before, user("More")]
    server.will(BAD_SIGNATURE, stream(*thought(0, "Hm.", "New"), *said(1, "Hi"), end()))
    events = await ask(server, http, asking(*turns))
    assert text_of(events) == "Hi" and events[-1].reason == "stop"
    first, second = (received.json["input"] for received in server.received[1:])
    assert first[1]["signature"] == "EpcC"
    assert [part["type"] for part in second] == ["user_input", "user_input", "user_input"]
    assert "Rome" in json.dumps(second[1]) and "21 C" in json.dumps(second[1])

    later = (await body_of(server, http, asking(*turns, answered(events), user("And more"))))["input"]
    assert later[:3] == second, "what was refused once stays text"
    assert later[3]["signature"] == "New", "what came after it goes back as it came"


async def test_a_signature_that_is_refused_twice_is_an_error(server, http):
    server.will(stream(*G01))
    before = answered(await ask(server, http), "18 C", "21 C")
    server.will(BAD_SIGNATURE, BAD_SIGNATURE)
    (error,) = await ask(server, http, asking(user("Weather?"), before))
    assert (error.kind, error.detail) == ("invalid_request", "Thought signature is not valid.")
    assert len(server.received) == 3


async def test_an_answer_that_has_begun_is_never_asked_for_again(server, http):
    server.will(stream(*G01))
    before = answered(await ask(server, http), "18 C", "21 C")
    late = {"event_type": "error", "error": {"code": "invalid_argument", "message": "Bad signature."}}
    server.will(stream(*said(0, "Hel"), late))
    *events, error = await ask(server, http, asking(user("Weather?"), before))
    assert text_of(events) == "Hel" and error.kind == "invalid_request"


async def test_a_request_begins_with_the_same_bytes_as_the_one_before(server, http):
    server.will(stream(*G01))
    turns = [user("Weather?"), answered(await ask(server, http, asking(user("Weather?"))), "18 C", "21 C")]
    one = json.dumps((await body_of(server, http, asking(*turns)))["input"])
    other = json.dumps((await body_of(server, http, asking(*turns, user("And now?"))))["input"])
    assert other.startswith(one.removesuffix("]"))


@pytest.mark.parametrize(
    ("outcome", "told"),
    [
        (ToolOutcome("fc_1", "get_weather", [Text("18 C"), PNG]), {"result": [words("18 C"), PICTURE]}),
        (ToolOutcome("fc_1", "get_weather", [Text(""), PNG]), {"result": [PICTURE]}),
        (ToolOutcome("fc_1", "get_weather", [Text("One"), Text("Two")]), {"result": "One\n\nTwo"}),
        (ToolOutcome("fc_1", "get_weather", [Text("No city.")], failed=True), {"result": "No city.", "is_error": True}),
        (ToolOutcome("fc_1", "get_weather", [Text("")]), {"result": "The tool gave no output."}),
    ],
)
async def test_a_result_says_what_the_tool_gave(server, http, outcome, told):
    server.will(stream(*call(0, "fc_1", "get_weather", "{}"), end("requires_action")))
    turn = answered(await ask(server, http), "")
    turn.steps[0].outcomes = [outcome]
    body = await body_of(server, http, asking(user("Weather?"), turn))
    assert body["input"][-1] == {"type": "function_result", "call_id": "fc_1", "name": "get_weather"} | told


async def test_a_call_that_never_got_a_result_is_not_sent_because_it_would_be_refused(server, http):
    server.will(stream(*G01))
    turn = answered(await ask(server, http), "18 C", "21 C")
    del turn.steps[0].outcomes[1]
    body = await body_of(server, http, asking(user("Weather?"), turn, user("And?")))
    assert [part["type"] for part in body["input"]] == [
        "user_input",
        "thought",
        "function_call",
        "function_result",
        "user_input",
    ]


async def test_what_other_models_did_is_told_as_text_because_their_calls_have_no_signature(server, http):
    calls = [ToolCall("call_1", "get_weather", {"city": "Zürich"}), ToolCall("call_2", "get_time", {})]
    outcomes = [
        ToolOutcome("call_1", "get_weather", [Text("18 C"), PNG]),
        ToolOutcome("call_2", "get_time", [Text("The clock is broken.")], failed=True),
    ]
    turn = ReplyTurn([Step("Let me check.", calls, outcomes), Step("It is 18 C.")])
    body = await body_of(server, http, asking(user("Weather?"), turn, user("Thanks"), tools=[WEATHER, CLOCK]))
    question, before, told, after, thanks = body["input"]
    assert question["type"] == told["type"] == thanks["type"] == "user_input"
    assert before == {"type": "model_output", "content": [words("Let me check.")]}
    assert after == {"type": "model_output", "content": [words("It is 18 C.")]}
    weather, result, picture, clock, failure = told["content"]
    assert "get_weather" in weather["text"] and '{"city": "Zürich"}' in weather["text"]
    assert result == words("18 C") and picture == PICTURE
    assert "get_time" in clock["text"] and "failed" in clock["text"] and failure == words("The clock is broken.")


# ---- Google Search ----

CITED = [
    {"type": "url_citation", "url": "https://a.example/1", "title": "One", "start_index": 0, "end_index": 9},
    {"type": "url_citation", "url": "https://b.example/2", "start_index": 0, "end_index": 9},
    {"type": "place_citation", "name": "A café"},
]
SEARCHED = [
    CREATED,
    *step(
        0,
        {"type": "google_search_call", "arguments": {"queries": ["gemini news", "gemini release"]}, "signature": "S1"},
        type="google_search_call",
        id="gs_1",
        arguments={},
    ),
    *step(
        1,
        {"type": "google_search_result", "result": [{"search_suggestions": "<div></div>"}], "signature": "S2"},
        type="google_search_result",
        call_id="gs_1",
        result=[],
    ),
    *step(
        2,
        words("It is out"),
        {"type": "text_annotation_delta", "annotations": CITED},
        words("."),
        {"type": "text_annotation_delta", "annotations": CITED[:1]},
        type="model_output",
    ),
    end(),
    DONE,
]


async def test_a_search_shows_its_words_and_the_pages_the_answer_cites(server, http, every_way):
    server.will(stream(*SEARCHED))
    events = await ask(server, http, asking(web_search=True))
    assert events[:-1] == [
        ProviderSearch("gs_1", "gemini news, gemini release"),
        ProviderSearch("gs_1", "gemini news, gemini release", done=True),
        TextDelta("It is out"),
        Sources([Source("https://a.example/1", "One"), Source("https://b.example/2")]),
        TextDelta("."),
        Usage(),
    ]
    assert events[-1].reason == "stop"
    assert server.request.json["tools"] == [{"type": "google_search"}]


async def test_a_search_goes_back_whole(server, http):
    server.will(stream(*SEARCHED))
    assert await sent_back(server, http, await ask(server, http, asking(web_search=True))) == [
        {
            "type": "google_search_call",
            "id": "gs_1",
            "arguments": {"queries": ["gemini news", "gemini release"]},
            "signature": "S1",
        },
        {
            "type": "google_search_result",
            "call_id": "gs_1",
            "result": [{"search_suggestions": "<div></div>"}],
            "signature": "S2",
        },
        {"type": "model_output", "content": [words("It is out.") | {"annotations": [*CITED, CITED[0]]}]},
    ]


async def test_a_page_cited_before_there_is_any_text_is_shown_too(server, http):
    server.will(
        stream(*step(0, {"type": "text_annotation", "annotations": CITED[:1]}, words("Hi"), type="model_output"), end())
    )
    events = await ask(server, http, asking(web_search=True))
    assert events[:2] == [Sources([Source("https://a.example/1", "One")]), TextDelta("Hi")]


# ---- refusals ----

BAD_KEY = reply(
    {
        "error": {
            "code": 400,
            "message": "API key not valid. Please pass a valid API key.",
            "status": "INVALID_ARGUMENT",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": "API_KEY_INVALID",
                    "domain": "googleapis.com",
                }
            ],
        }
    },
    400,
)
LIMIT = reply(
    [{"error": {"code": 429, "message": "You exceeded your current quota.", "status": "RESOURCE_EXHAUSTED"}}], 429
)


@pytest.mark.parametrize(
    ("answer", "kind", "tries"),
    [
        (BAD_KEY, "bad_key", 1),
        (LIMIT, "rate_limit", 3),
        (refused("The model is overloaded.", 503, "UNAVAILABLE"), "overloaded", 3),
        (refused("models/gemini-x is not found.", 404, "NOT_FOUND"), "unknown_model", 1),
        (refused(f"The caller {KEY} may not do this.", 403, "PERMISSION_DENIED"), "no_permission", 1),
    ],
)
async def test_a_refused_request_says_why(server, http, no_waiting, answer, kind, tries):
    server.on(INTERACTIONS, answer)
    (error,) = await ask(server, http)
    assert error.kind == kind and len(server.received) == tries
    assert KEY not in str(error.as_dict())


@pytest.mark.parametrize(
    ("message", "quirk", "left"),
    [
        ("Thinking level is not supported for this model.", "reasoning", {"seed", "max_output_tokens"}),
        ("The level XHIGH is not supported by the thinking of this model.", "reasoning", {"seed", "max_output_tokens"}),
        ("Unsupported parameter: 'seed'", "seed", {"thinking_level", "thinking_summaries", "max_output_tokens"}),
        ("max_output_tokens is not supported", "max_output", {"seed", "thinking_level", "thinking_summaries"}),
    ],
)
async def test_a_refused_field_is_left_out_and_remembered(server, http, message, quirk, left):
    request = asking(effort="xhigh", params={"seed": 7}, max_output=700)
    server.will(refused(message), stream(*G02))
    events = await ask(server, http, request)
    assert events[:2] == [Learned(quirk), TextDelta("Hel")]
    second = server.received[1].json
    assert second["generation_config"].keys() == left

    known = await body_of(server, http, request, quirks={HELIUM.id: [quirk], "another": ["seed"]})
    assert known == second


async def test_tools_and_pictures_are_left_out_when_the_model_refuses_them(server, http):
    server.will(
        refused("Tool use is not supported by this model."),
        refused("Image input is not supported by this model."),
        stream(*G02),
    )
    events = await ask(server, http, asking(user(PNG, "What is this?"), tools=[CLOCK], web_search=True))
    assert events[:2] == [Learned("tools"), Learned("images")]
    body = server.received[2].json
    assert "tools" not in body
    assert [part["type"] for part in body["input"][0]["content"]] == ["text", "text"]


async def test_a_refused_field_nobody_sent_is_an_error(server, http):
    server.will(refused("Unsupported parameter: 'metadata'"))
    (error,) = await ask(server, http)
    assert error.kind == "unsupported_parameter"


# ---- models ----


async def models(server, http, *entries, **page) -> list[ModelInfo]:
    server.will(reply({"models": list(entries)} | page))
    return await Adapter().models(http, server.target(""))


async def test_the_list_says_what_google_knows_and_leaves_the_rest_open(server, http):
    listed = {
        "name": "models/gemini-helium",
        "displayName": "Gemini Helium",
        "description": "Fast.",
        "inputTokenLimit": 1_048_576,
        "outputTokenLimit": 65_536,
        "supportedGenerationMethods": ["generateContent", "countTokens"],
        "thinking": True,
    }
    (model,) = await models(server, http, listed)
    assert model.model_dump(exclude_unset=True) == {
        "id": "gemini-helium",
        "name": "Gemini Helium",
        "context": 1_048_576,
        "max_output": 65_536,
        "reasoning": {},
    }
    assert server.request.path == "/v1beta/models?pageSize=1000"
    assert server.request.headers["x-goog-api-key"] == KEY


async def test_a_list_in_several_pages_is_read_to_its_end(server, http):
    chat = {
        "name": "models/gemini-helium",
        "inputTokenLimit": 1_048_576,
        "supportedGenerationMethods": ["generateContent"],
    }
    embedding = {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]}
    server.will(reply({"models": [chat], "nextPageToken": "p2"}), reply({"models": [embedding]}))
    found = await Adapter().models(http, server.target(""))
    assert [(model.id, model.kind) for model in found] == [
        ("gemini-helium", "chat"),
        ("gemini-embedding-001", "embedding"),
    ]
    assert server.received[1].path == "/v1beta/models?pageSize=1000&pageToken=p2"


async def test_a_list_that_never_ends_does_not_hold_podium_up(server, http):
    entry = {"name": "models/m", "supportedGenerationMethods": ["generateContent"]}
    server.on("/v1beta/models", reply({"models": [entry], "nextPageToken": "same"}))
    assert {model.id for model in await Adapter().models(http, server.target(""))} == {"m"}
    assert len(server.received) == 2


async def test_a_list_with_ever_new_pages_ends_too(server, http):
    entry = {"name": "models/m", "supportedGenerationMethods": ["generateContent"]}
    server.on("/v1beta/models", lambda _: reply({"models": [entry], "nextPageToken": str(len(server.received))}))
    async with asyncio.timeout(1):
        assert {model.id for model in await Adapter().models(http, server.target(""))} == {"m"}


async def test_models_that_cannot_chat_and_broken_entries_are_skipped(server, http):
    entries = [
        {"name": "models/ok", "supportedGenerationMethods": ["generateContent"], "displayName": None},
        {"name": "models/veo", "supportedGenerationMethods": ["predictLongRunning"]},
        {"name": "models/aqa"},
        {"supportedGenerationMethods": ["generateContent"]},
        "models/text",
        None,
    ]
    (model,) = await models(server, http, *entries)
    assert model.model_dump(exclude_unset=True) == {"id": "ok"}
    assert await models(server, http, models=None) == []


async def test_models_for_pictures_and_recordings_are_told_by_their_names(server, http):
    """Google's list says that they can do the same as a chat model, or nothing at all."""
    entries = [
        {"name": "models/gemini-nano-banana-3", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/gemini-3.5-transcribe", "supportedGenerationMethods": ["createInteraction"]},
        {"name": "models/gemini-3-flash-tts", "supportedGenerationMethods": ["generateContent"]},
    ]
    found = await models(server, http, *entries)
    assert [model.kind for model in found] == ["image", "transcription", "other"]


async def test_a_list_in_another_form_is_empty_and_no_crash(server, http):
    server.will(reply([{"name": "models/m"}]))
    assert await Adapter().models(http, server.target("")) == []


async def test_a_wrong_key_fails_the_list(server, http):
    server.will(BAD_KEY)
    with pytest.raises(ProviderError) as caught:
        await Adapter().models(http, server.target(""))
    assert caught.value.kind == "bad_key" and len(server.received) == 1


# ---- embeddings ----

EMBED = "/v1beta/models/gemini-embedding-001:batchEmbedContents"


async def embed(server, http, *texts: str) -> list[list[float]]:
    return await Adapter().embed(http, server.target(""), "gemini-embedding-001", list(texts))


async def test_every_text_gets_its_vector(server, http):
    server.will(reply({"embeddings": [{"values": [0.1, 0.2]}, {"values": [0.3, 0.4]}]}))
    assert await embed(server, http, "One", "Two") == [[0.1, 0.2], [0.3, 0.4]]
    assert (server.request.method, server.request.path) == ("POST", EMBED)
    assert server.request.headers["x-goog-api-key"] == KEY
    assert server.request.json == {
        "requests": [
            {"model": "models/gemini-embedding-001", "content": {"parts": [{"text": "One"}]}},
            {"model": "models/gemini-embedding-001", "content": {"parts": [{"text": "Two"}]}},
        ]
    }


async def test_many_texts_are_embedded_in_groups_google_accepts(server, http):
    def numbers(received) -> Answer:
        texts = [one["content"]["parts"][0]["text"] for one in received.json["requests"]]
        return reply({"embeddings": [{"values": [float(text)]} for text in texts]})

    server.on(EMBED, numbers)
    found = await embed(server, http, *[str(number) for number in range(250)])
    assert found == [[float(number)] for number in range(250)]
    assert [len(received.json["requests"]) for received in server.received] == [100, 100, 50]


async def test_no_texts_need_no_request(server, http):
    assert await embed(server, http) == [] and server.received == []


@pytest.mark.parametrize("answer", [{"embeddings": [{"values": [0.1]}]}, {"embeddings": [{}, {}]}, {}, [1, 2]])
async def test_a_missing_vector_is_an_error_and_not_a_wrong_match(server, http, answer):
    server.will(reply(answer))
    with pytest.raises(ProviderError) as caught:
        await embed(server, http, "One", "Two")
    assert caught.value.kind == "bad_response"


# ---- pictures and recordings by themselves ----


PAINTER = ModelInfo(id="gemini-nano-banana-3", kind="image")


async def test_a_picture_is_drawn_in_the_shape_that_was_asked_for(server, http):
    usage = {"total_input_tokens": 9, "total_output_tokens": 1290}
    server.will(stream(*step(0, PICTURE, words("Here."), type="model_output"), end(usage=usage)))
    drawn = await Adapter().draw(http, server.target(""), Drawing(PAINTER, "A fox in the snow", "wide"))
    assert (drawn.images, drawn.usage) == ([PNG], Usage(input=9, output=1290))
    sent = server.request.json
    assert (server.request.path, sent["model"], sent["store"]) == (INTERACTIONS, "gemini-nano-banana-3", False)
    assert sent["response_format"] == {"type": "image", "aspect_ratio": "3:2"}
    assert sent["input"] == [{"type": "user_input", "content": [words("A fox in the snow")]}]


async def test_a_picture_to_change_goes_along(server, http):
    server.will(stream(*step(0, PICTURE, type="model_output"), end()))
    await Adapter().draw(http, server.target(""), Drawing(PAINTER, "A red hat", given=[PNG]))
    assert server.request.json["input"] == [{"type": "user_input", "content": [PICTURE, words("A red hat")]}]
    assert server.request.json["response_format"] == {"type": "image"}


async def test_words_instead_of_a_picture_are_an_error_that_quotes_them(server, http):
    server.will(stream(*said(0, "I cannot draw that person."), end()))
    with pytest.raises(ProviderError, match="answered without a picture") as caught:
        await Adapter().draw(http, server.target(""), Drawing(PAINTER, "Somebody famous"))
    assert (caught.value.kind, caught.value.detail) == ("bad_response", "I cannot draw that person.")


@pytest.mark.parametrize("data", ["a", "\u00e4", 5, None])
async def test_a_picture_that_arrives_broken_is_an_error_and_no_crash(server, http, data):
    broken = {"type": "image", "mime_type": "image/png", "data": data}
    server.will(stream(*step(0, broken, type="model_output"), end()))
    with pytest.raises(ProviderError) as caught:
        await Adapter().draw(http, server.target(""), Drawing(PAINTER, "A fox"))
    assert caught.value.kind == "bad_response"


async def test_a_recording_is_written_down(server, http):
    usage = {"total_input_tokens": 64, "total_output_tokens": 3}
    steps = [{"type": "model_output", "content": [words(" Good morning. ")]}]
    server.will(reply({"id": "v1_abc", "status": "completed", "steps": steps, "usage": usage}))
    recording = Recording(b"spoken", "audio/webm")
    written = await Adapter().transcribe(http, server.target(""), "gemini-3.5-transcribe", recording)
    assert written == WrittenDown("Good morning.", Usage(input=64, output=3))
    assert server.request.path == INTERACTIONS
    assert server.request.json == {
        "model": "gemini-3.5-transcribe",
        "stream": False,
        "store": False,
        "input": [{"type": "audio", "mime_type": "audio/webm", "data": "c3Bva2Vu"}],
    }


async def test_a_recording_that_is_refused_says_why(server, http):
    server.will(refused("Unsupported MIME type: audio/webm"))
    with pytest.raises(ProviderError) as caught:
        await Adapter().transcribe(http, server.target(""), "m", Recording(b"spoken", "audio/webm"))
    assert "Unsupported MIME type" in caught.value.detail
