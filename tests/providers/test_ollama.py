"""Ollama over its own API: how much of a chat it holds, what goes out, what comes back, and which models are there."""

import asyncio
import json

import pytest

from app.providers.base import (
    Done,
    Drawing,
    Image,
    Learned,
    ModelInfo,
    Pdf,
    ProviderError,
    Reasoning,
    ReasoningDelta,
    Recording,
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
from app.providers.ollama import Adapter, load
from tests.providers.wire import KEY, NOTHING, Answer, calls_of, collect, ndjson, reasoning_of, reply, text_of

QWEN = ModelInfo(id="qwen3", images=True, tools=True, reasoning=Reasoning(can_turn_off=True))
GPT_OSS = ModelInfo(id="gpt-oss", reasoning=Reasoning(efforts=["low", "medium", "high"], default="medium"))
UNKNOWN = ModelInfo(id="something-new")
WEATHER = ToolSpec("get_weather", "Current weather for a city", {"type": "object", "properties": {"city": {}}})
CLOCK = ToolSpec("get_time", "The time of day", {"type": "object"})
PNG = Image(b"\x89PNG", "image/png")

# ---- streams, as Ollama sends them ----


def line(message: dict, **more) -> dict:
    said = {"role": "assistant", "content": ""} | message
    return {"model": "qwen3", "created_at": "2026-12-24T10:00:00.1Z", "message": said, "done": False} | more


def end(reason: str = "stop", **more) -> dict:
    return line({}, done=True, done_reason=reason, **more)


def call(name: str, arguments: dict, **more) -> dict:
    return {**more, "function": {"index": 0, "name": name, "arguments": arguments}}


# The cases O01 to O06 of the research notes.
COUNTED = {
    "total_duration": 182242375,
    "load_duration": 41295167,
    "prompt_eval_count": 169,
    "prompt_eval_cached_count": 100,
    "prompt_eval_duration": 24573166,
    "eval_count": 15,
    "eval_duration": 115959084,
}
O01 = [line({"thinking": "Hm."}), line({"content": "Hello"}), end(**COUNTED)]
O02 = [
    line({"tool_calls": [call("get_weather", {"city": "Tokyo"}, id="call_abc")]}),
    line({"tool_calls": [{"function": {"name": "get_weather", "arguments": {"city": "Paris"}}}]}),
    end(prompt_eval_count=169, eval_count=15),
]
O03 = [line({"content": "Hel"}), {"error": "an error was encountered while running the model"}]
O04 = [line({"content": "Hel"})]
O05 = (
    b'{"model":"m","message":{"role":"assistant","content":"a\xe2\x80\xa8b"},"done":false}\r\n'
    b'{"model":"m","message":{"role":"assistant","content":""},"done":true,"done_reason":"length"}'
)
O06 = [end("load")]

TOO_LONG = (
    "the prompt is longer than the context length currently available to the model; shorten the prompt, "
    "adjust the context length in settings, or use a model with a longer context length"
)


# ---- asking ----


def shown(longest: int | None = 40_960, can: tuple = ("completion", "tools", "thinking"), **more) -> Answer:
    """What Ollama tells about one model."""
    facts = {"general.architecture": "qwen3"} | ({"qwen3.context_length": longest} if longest else {})
    return reply({"capabilities": list(can), "model_info": facts} | more)


@pytest.fixture(autouse=True)
def known_model(server):
    server.on("/api/show", shown())


def user(*blocks) -> UserTurn:
    return UserTurn([Text(block) if isinstance(block, str) else block for block in blocks])


def asking(*turns, **changes) -> Request:
    return Request(**{"model": QWEN, "system": "", "turns": list(turns) or [user("Hello")]} | changes)


async def ask(server, http, request: Request | None = None, **target) -> list:
    return await collect(Adapter().stream(http, at(server, **target), request or asking()))


def at(server, **changes):
    known = {"name": "Ollama", "preset": "ollama", "protocol": "ollama", "key": ""}
    return server.target(changes.pop("base", ""), **known | changes)


def asked(server, path: str = "/api/chat") -> list[dict]:
    return [one.json for one in server.received if one.path == path]


async def body_of(server, http, request: Request | None = None, **target) -> dict:
    """What the server gets to read."""
    server.will(ndjson(*O01))
    assert text_of(await ask(server, http, request, **target)) == "Hello"
    return asked(server)[-1]


def answered(events: list, *results: str) -> ReplyTurn:
    """The answer as the chat remembers it. Postgres sorts the keys of what it stores."""
    calls = [ToolCall(call.id, call.name, dict(sorted(call.input.items()))) for call in calls_of(events)]
    outcomes = [ToolOutcome(call.id, call.name, [Text(result)]) for call, result in zip(calls, results, strict=True)]
    stored = json.loads(json.dumps(events[-1].replay, sort_keys=True))
    return ReplyTurn([Step(text_of(events), calls, outcomes, stored)])


# ---- what comes back ----


async def test_thinking_text_and_numbers_arrive_in_order(server, http, every_way):
    server.will(ndjson(*O01))
    assert await ask(server, http) == [
        ReasoningDelta("Hm."),
        TextDelta("Hello"),
        Usage(input=169, output=15, cached=100),
        Done("stop"),
    ]


async def test_calls_in_several_lines_are_told_apart_also_without_an_id(server, http, every_way):
    server.will(ndjson(*O02))
    events = await ask(server, http)
    tokyo, paris = calls_of(events)
    assert tokyo == ToolCallReady("call_abc", "get_weather", {"city": "Tokyo"})
    assert paris.input == {"city": "Paris"} and paris.id not in ("", "call_abc")
    assert events[:2] == [ToolCallStarted("call_abc", "get_weather"), ToolCallStarted(paris.id, "get_weather")]
    assert events[-1].reason == "tools"


async def test_an_error_in_the_middle_keeps_the_text_before_it(server, http, every_way):
    server.will(ndjson(*O03))
    *events, error = await ask(server, http)
    assert text_of(events) == "Hel"
    assert error.kind == "overloaded" and error.detail == "an error was encountered while running the model"


@pytest.mark.parametrize("how", ["clean", "cut", "reset"])
async def test_a_stream_without_its_last_line_is_interrupted_and_runs_no_tool(server, http, every_way, how):
    server.will(ndjson(*O04, O02[0], end=how))
    *events, error = await ask(server, http)
    assert text_of(events) == "Hel" and not calls_of(events)
    assert error.kind == "interrupted"


async def test_an_end_without_a_reason_comes_from_a_crash(server, http):
    server.will(ndjson(*O04, line({}, done=True)))
    *events, error = await ask(server, http)
    assert text_of(events) == "Hel" and error.kind == "interrupted"


async def test_a_stream_with_nothing_in_it_says_so(server, http):
    server.will(ndjson())
    (error,) = await ask(server, http)
    assert error.kind == "interrupted" and "nothing" in error.message


async def test_only_real_line_ends_cut_lines(server, http, every_way):
    server.will(ndjson(O05))
    events = await ask(server, http)
    assert text_of(events) == "a\u2028b" and events[-1] == Done("length")


async def test_a_call_in_an_answer_that_was_cut_off_never_runs(server, http):
    server.will(ndjson(O02[0], end("length")))
    events = await ask(server, http)
    assert not calls_of(events) and events[-1] == Done("length")


async def test_loading_alone_says_nothing_in_the_chat(server, http, every_way):
    server.will(ndjson(*O06))
    assert await ask(server, http) == [Usage(), Done("stop")]


async def test_text_in_the_last_line_is_not_lost(server, http):
    server.will(ndjson(line({"content": "Hi"}, done=True, done_reason="stop")))
    assert text_of(await ask(server, http)) == "Hi"


async def test_an_answer_in_one_piece_is_an_answer_too(server, http):
    server.will(reply(line({"thinking": "Hm.", "content": "Hi"}, done=True, done_reason="stop")))
    events = await ask(server, http)
    assert reasoning_of(events) == "Hm." and text_of(events) == "Hi"


async def test_lines_that_are_empty_or_unknown_do_no_harm(server, http):
    server.will(ndjson(b"\n", b"[]\n", {"news": 1}, line({"tool_calls": None, "thinking": None}), *O01))
    assert text_of(await ask(server, http)) == "Hello"


async def test_arguments_that_are_no_object_are_handed_over_as_they_are(server, http):
    calls = [call("a", None), call("b", '{"city":')]
    server.will(ndjson(line({"tool_calls": calls}), end()))
    empty, broken = calls_of(await ask(server, http))
    assert (empty.input, empty.broken) == ({}, None)
    assert (broken.input, broken.broken) == ({}, '{"city":')


async def test_stopping_hangs_up(server, http):
    server.will(ndjson(line({"content": "Hel"}), server.left))
    events = Adapter().stream(http, at(server), asking())
    assert await anext(events) == TextDelta("Hel")
    await events.aclose()
    async with asyncio.timeout(0.1):
        await server.left.wait()


async def test_the_connection_is_used_again(server, http):
    server.will(ndjson(*O01), ndjson(*O01))
    await ask(server, http)
    await ask(server, http)
    assert server.connections == 1


# ---- how much of a chat the model holds ----


@pytest.mark.parametrize(("longest", "size"), [(8_192, 8_192), (262_144, 32_768), (None, 32_768)])
async def test_a_model_gets_its_whole_length_up_to_what_a_computer_can_usually_hold(server, http, longest, size):
    server.on("/api/show", shown(longest))
    assert (await body_of(server, http))["options"] == {"num_ctx": size}


@pytest.mark.parametrize(
    "told", [{"serving_context_length": 65_536}, {"parameters": 'stop      "<|end|>"\nnum_ctx                8192'}]
)
async def test_a_size_that_was_set_in_ollama_stays(server, http, told):
    server.on("/api/show", shown(262_144, **told))
    assert "options" not in await body_of(server, http)


async def test_what_the_person_set_in_podium_wins_and_needs_no_question(server, http):
    server.on("/api/show", shown(serving_context_length=65_536))
    options = {"num_ctx": 8_000}
    assert (await body_of(server, http, options=options))["options"] == {"num_ctx": 8_000}
    request = asking(params={"num_ctx": 16_000})
    assert (await body_of(server, http, request, options=options))["options"] == {"num_ctx": 16_000}
    assert not asked(server, "/api/show")


async def test_a_chat_that_is_too_long_is_an_error_and_never_cut_in_silence(server, http):
    server.will(reply({"error": TOO_LONG}, 400))
    (error,) = await ask(server, http)
    assert error.kind == "context_too_long" and error.detail == TOO_LONG
    body = asked(server)[0]
    assert body["truncate"] is False and body["shift"] is False


@pytest.mark.parametrize(("preset", "model"), [("ollama-cloud", "gpt-oss:120b"), ("ollama", "gpt-oss:120b-cloud")])
async def test_the_cloud_always_holds_the_most_and_is_not_asked(server, http, preset, model):
    body = await body_of(server, http, asking(model=ModelInfo(id=model)), preset=preset, key=KEY)
    assert "options" not in body and not asked(server, "/api/show")


# ---- what goes out ----


async def test_a_request_holds_what_ollama_needs_and_nothing_to_be_safe(server, http):
    assert await body_of(server, http, asking(system="Be kind.")) == {
        "model": "qwen3",
        "keep_alive": "30m",
        "shift": False,
        "options": {"num_ctx": 32_768},
        "stream": True,
        "truncate": False,
        "messages": [{"role": "system", "content": "Be kind."}, {"role": "user", "content": "Hello"}],
    }
    assert "authorization" not in server.received[-1].headers


@pytest.mark.parametrize("base", ["", "/", "/api", "/api/", "/v1"])
async def test_the_address_works_with_the_end_other_programs_want(server, http, base):
    await body_of(server, http, base=base)
    assert {one.path for one in server.received} == {"/api/show", "/api/chat"}


async def test_a_key_and_headers_of_the_person_go_along(server, http):
    await body_of(server, http, key=KEY, headers={"X-Room": "4"})
    assert all(one.headers["authorization"] == f"Bearer {KEY}" for one in server.received)
    assert all(one.headers["x-room"] == "4" for one in server.received)


async def test_settings_go_into_the_options(server, http):
    body = await body_of(server, http, asking(params={"temperature": 0.2, "top_k": 40}, max_output=500))
    assert body["options"] == {"num_ctx": 32_768, "temperature": 0.2, "top_k": 40, "num_predict": 500}


@pytest.mark.parametrize(
    ("model", "effort", "think"),
    [
        (QWEN, None, None),
        (QWEN, "none", False),
        (QWEN, "high", True),
        (GPT_OSS, "high", "high"),
        (GPT_OSS, "none", False),
        (GPT_OSS, "xhigh", True),
        (UNKNOWN, "low", True),
    ],
)
async def test_thinking_is_off_on_or_a_level_the_model_has(server, http, model, effort, think):
    assert (await body_of(server, http, asking(model=model, effort=effort))).get("think") == think


async def test_pictures_go_out_as_bare_base64_and_pdfs_as_their_text(server, http):
    turn = user("Look", PNG, Pdf(b"%PDF", "plan.pdf", "Step one"))
    (message,) = (await body_of(server, http, asking(turn)))["messages"]
    assert message == {
        "role": "user",
        "content": 'Look\n\n<file name="plan.pdf">\nStep one\n</file>',
        "images": ["iVBORw=="],
    }


async def test_a_model_that_cannot_see_gets_words_instead(server, http):
    request = asking(user("Look", PNG), model=ModelInfo(id="llama3.2", images=False))
    (message,) = (await body_of(server, http, request))["messages"]
    assert message == {"role": "user", "content": "Look\n\n[a picture, which this model cannot see]"}


async def test_empty_turns_are_never_sent(server, http):
    turns = [user("Hello"), ReplyTurn([Step()]), user(" "), user("Still there?")]
    body = await body_of(server, http, asking(*turns))
    assert [message["content"] for message in body["messages"]] == ["Hello", "Still there?"]


async def test_tools_are_sorted_and_go_out_as_they_are(server, http):
    body = await body_of(server, http, asking(tools=[WEATHER, CLOCK]))
    clock, weather = body["tools"]
    assert weather == {
        "type": "function",
        "function": {"name": WEATHER.name, "description": WEATHER.description, "parameters": WEATHER.schema},
    }
    assert clock["function"]["name"] == "get_time"


async def test_an_answer_with_calls_goes_back_with_its_thinking_and_its_results(server, http):
    arguments = {"unit": "C", "city": "Tokyo"}
    calls = [call("get_weather", arguments, id="call_abc")]
    server.will(ndjson(line({"thinking": "Let me "}), line({"thinking": "look."}), line({"tool_calls": calls}), end()))
    turn = answered(await ask(server, http), "18 C")
    body = await body_of(server, http, asking(user("Weather?"), turn))
    assert body["messages"][1:] == [
        {
            "role": "assistant",
            "content": "",
            "thinking": "Let me look.",
            "tool_calls": [{"id": "call_abc", "function": {"name": "get_weather", "arguments": arguments}}],
        },
        {"role": "tool", "tool_name": "get_weather", "tool_call_id": "call_abc", "content": "18 C"},
    ]
    sent = body["messages"][1]["tool_calls"][0]["function"]["arguments"]
    assert list(sent) == ["unit", "city"], "in another order Ollama has to read the whole chat again"


async def test_what_another_model_did_goes_out_without_its_thinking(server, http):
    outcome = ToolOutcome("toolu_1", "get_weather", [Text("18 C"), PNG])
    turn = ReplyTurn([Step("Looking.", [ToolCall("toolu_1", "get_weather", {"city": "Rome"})], [outcome])])
    said, result = (await body_of(server, http, asking(user("Weather?"), turn)))["messages"][1:]
    assert said["content"] == "Looking." and "thinking" not in said
    assert said["tool_calls"][0]["function"]["arguments"] == {"city": "Rome"}
    assert result["content"] == "18 C" and result["images"] == ["iVBORw=="]


async def test_every_call_that_is_sent_has_its_result_and_every_result_has_words(server, http):
    calls = [ToolCall("1", "get_time", {}), ToolCall("2", "get_time", {})]
    turn = ReplyTurn([Step("", calls, [ToolOutcome("2", "get_time", [Text("")])])])
    said, result = (await body_of(server, http, asking(user("Hi"), turn)))["messages"][1:]
    assert [one["id"] for one in said["tool_calls"]] == ["2"]
    assert result["content"] == "The tool gave no output."


# ---- refusals ----


@pytest.mark.parametrize(
    ("status", "text", "kind", "tries"),
    [
        (404, "model 'qwen9' not found", "unknown_model", 1),
        (404, "404 page not found", "unknown_model", 1),
        (503, "server busy, please try again.  maximum pending requests exceeded", "overloaded", 3),
        (402, "you have used all of your credits", "no_credit", 1),
        (400, "invalid options", "invalid_request", 1),
    ],
)
async def test_a_refused_request_says_why(server, http, no_waiting, status, text, kind, tries):
    server.will(*[reply({"error": text}, status)] * tries)
    (error,) = await ask(server, http)
    assert (error.kind, error.detail, error.status) == (kind, text, status)
    assert len(asked(server)) == tries


async def test_a_model_that_is_not_there_comes_with_the_way_to_get_it(server, http):
    server.on("/api/show", reply({"error": "model 'qwen3' not found"}, 404))
    (error,) = await ask(server, http)
    assert "ollama pull qwen3" in error.message and not asked(server)
    server.will(reply({"error": "model 'qwen3' not found"}, 404))
    (error,) = await ask(server, http, preset="ollama-cloud", key=KEY)
    assert error.kind == "unknown_model" and "pull" not in error.message


async def test_a_model_that_is_too_large_for_the_computer_says_so(server, http, no_waiting):
    told = "model requires more system memory (12.0 GiB) than is available (8.0 GiB)"
    server.on("/api/chat", reply({"error": told}, 500))
    (error,) = await ask(server, http)
    assert "needs more memory" in error.message and "smaller model" in error.message
    assert (error.detail, error.status) == (told, 500)


async def test_a_cloud_model_says_how_to_sign_in_unless_there_is_a_key(server, http):
    refusal = reply({"error": "unauthorized", "signin_url": "https://ollama.com/connect"}, 401)
    server.will(refusal, refusal)
    request = asking(model=ModelInfo(id="gpt-oss:120b-cloud"))
    (error,) = await ask(server, http, request)
    assert error.kind == "bad_key" and "ollama signin" in error.message
    (error,) = await ask(server, http, request, key=KEY)
    assert error.kind == "bad_key" and "key" in error.message


async def test_a_server_that_wants_a_key_is_not_taken_for_the_cloud(server, http):
    server.on("/api/show", reply({"error": "unauthorized"}, 401))
    (error,) = await ask(server, http)
    assert error.kind == "bad_key" and "signin" not in error.message


async def test_when_ollama_does_not_run_the_error_names_what_to_start(http, server):
    target = at(server, base_url="http://127.0.0.1:9")
    (error,) = await collect(Adapter().stream(http, target, asking()))
    assert error.kind == "not_running" and "Start Ollama" in error.message


@pytest.mark.parametrize(
    ("text", "quirk", "field"),
    [
        ('"qwen3" does not support thinking', "reasoning", "think"),
        ("registry.ollama.ai/library/qwen3:latest does not support tools", "tools", "tools"),
    ],
)
async def test_a_refused_field_is_left_out_and_remembered(server, http, text, quirk, field):
    request = asking(effort="high", tools=[WEATHER])
    server.will(reply({"error": text}, 400), ndjson(*O01))
    events = await ask(server, http, request)
    assert events[0] == Learned(quirk) and text_of(events) == "Hello"
    first, second = asked(server)
    assert field in first and first.keys() - second.keys() == {field}
    assert field not in await body_of(server, http, request, quirks={"qwen3": [quirk]})


async def test_pictures_become_words_when_the_model_refuses_them(server, http):
    server.will(reply({"error": "image input is not supported - hint: you may need the mmproj"}, 500), ndjson(*O01))
    events = await ask(server, http, asking(user("Look", PNG)))
    assert events[0] == Learned("images")
    assert "images" in asked(server)[0]["messages"][0] and "images" not in asked(server)[1]["messages"][0]


async def test_a_refused_field_nobody_sent_is_an_error(server, http):
    server.will(reply({"error": '"embeddinggemma" does not support chat'}, 400))
    (error,) = await ask(server, http)
    assert error.kind == "unsupported_parameter" and len(asked(server)) == 1


# ---- models ----


def listed(*names: str, **more) -> Answer:
    return reply({"models": [{"name": name, "model": name, "size": 4_683, "digest": "0a", **more} for name in names]})


def nothing_loaded(server) -> None:
    server.on("/api/ps", reply({"models": []}))


async def test_the_list_says_what_each_model_can_do(server, http):
    thinking = {"values": [False, "low", "medium", "high"], "default": "medium"}
    about = {
        "gpt-oss:20b": shown(131_072, thinking=thinking),
        "gemma4:latest": shown(8_192, can=("completion", "vision", "audio")),
        "embeddinggemma:latest": shown(2_048, can=("embedding",)),
        "whisper:latest": shown(None, can=("audio",)),
        "z-image:latest": shown(None, can=("image",)),
    }
    server.on("/api/tags", listed(*about))
    server.on("/api/show", lambda request: about[request.json["model"]])
    server.on("/api/ps", reply({"models": [{"name": "gemma4:latest", "size": 5, "size_vram": 5}]}))
    gpt_oss, gemma, embedding, whisper, painter = await Adapter().models(http, at(server))
    assert gpt_oss == ModelInfo(
        id="gpt-oss:20b",
        context=32_768,
        images=False,
        pdfs=False,
        tools=True,
        reasoning=Reasoning(efforts=["low", "medium", "high"], default="medium", can_turn_off=True),
        transcribes=False,
        loaded=False,
        size=4_683,
    )
    assert (gemma.context, gemma.images, gemma.tools, gemma.loaded, gemma.note) == (8_192, True, False, True, "")
    assert gemma.reasoning is None
    assert (embedding.kind, whisper.kind, painter.kind) == ("embedding", "transcription", "other")
    assert (gemma.kind, gemma.transcribes, gpt_oss.transcribes) == ("chat", True, False)


@pytest.mark.parametrize(
    ("thinking", "known"),
    [
        (None, Reasoning(can_turn_off=True)),
        ({"values": [True, False], "default": True}, Reasoning(can_turn_off=True)),
        ({"values": ["low", "high"], "default": "low"}, Reasoning(efforts=["low", "high"], default="low")),
        ({"values": [False], "default": False}, None),
    ],
)
async def test_the_ways_to_think_are_the_ones_ollama_names(server, http, thinking, known):
    server.on("/api/tags", listed("qwen3:8b"))
    server.on("/api/show", shown(**({"thinking": thinking} if thinking else {})))
    nothing_loaded(server)
    (model,) = await Adapter().models(http, at(server))
    assert model.reasoning == known


@pytest.mark.parametrize(
    ("told", "options", "size"),
    [
        ({"serving_context_length": 65_536}, {}, 65_536),
        ({"serving_context_length": 65_536}, {"num_ctx": 16_000}, 16_000),
        ({}, {"num_ctx": 500_000}, 262_144),
    ],
)
async def test_the_list_gives_the_size_a_chat_can_really_have(server, http, told, options, size):
    server.on("/api/tags", listed("qwen3:8b"))
    server.on("/api/show", shown(262_144, **told))
    nothing_loaded(server)
    (model,) = await Adapter().models(http, at(server, options=options))
    assert model.context == size


async def test_an_old_ollama_that_names_no_abilities_has_plain_chat_models(server, http):
    server.on("/api/tags", listed("llama3.2:latest", details={"family": "llama"}))
    server.on("/api/show", reply({"details": {"family": "llama"}}))
    server.on("/api/ps", Answer(status=404))
    (model,) = await Adapter().models(http, at(server))
    assert model == ModelInfo(id="llama3.2:latest", context=32_768, pdfs=False, size=4_683)
    assert "tools" not in model.model_fields_set, "the catalog may know"


async def test_a_model_that_cannot_be_shown_does_not_spoil_the_list(server, http):
    listing = listed("broken:latest", "fine:latest", capabilities=["completion"], details={"context_length": 4_096})
    server.on("/api/tags", listing)
    server.on("/api/show", lambda one: reply({"error": "x"}, 400) if "broken" in one.json["model"] else shown())
    nothing_loaded(server)
    broken, fine = await Adapter().models(http, at(server))
    assert (broken.id, broken.kind, broken.context, broken.tools) == ("broken:latest", "chat", 4_096, False)
    assert fine.tools is True


async def test_models_are_looked_up_a_few_at_a_time_and_stay_in_order(server, http):
    names = [f"m{number}:latest" for number in range(9)]
    server.on("/api/tags", listed(*names))
    slow = shown()
    server.on("/api/show", Answer(slow.body, headers=slow.headers, wait=0.01))
    nothing_loaded(server)
    assert [model.id for model in await Adapter().models(http, at(server))] == names
    assert 1 < server.connections <= 4


async def test_a_model_that_is_partly_on_the_processor_says_that_it_is_slow(server, http):
    server.on("/api/tags", listed("qwen3"))
    server.on("/api/ps", reply({"models": [{"model": "qwen3:latest", "size": 9_000, "size_vram": 4_000}]}))
    (model,) = await Adapter().models(http, at(server))
    assert model.loaded is True and "slow" in model.note


@pytest.mark.parametrize("answer", [{"models": []}, {"models": None}, {"models": [{}, None, 7]}, []])
async def test_nothing_installed_and_broken_entries_are_an_empty_list(server, http, answer):
    server.on("/api/tags", reply(answer))
    nothing_loaded(server)
    assert await Adapter().models(http, at(server)) == []


async def test_a_wrong_key_for_the_cloud_fails_the_list_although_anyone_may_read_it(server, http):
    server.on("/api/tags", listed("gpt-oss:120b"))
    server.on("/api/balance", reply({"error": "unauthorized"}, 401))
    (error,) = await collect(as_stream(Adapter().models(http, at(server, preset="ollama-cloud", key=KEY))))
    assert error.kind == "bad_key" and KEY not in error.message + error.detail


async def test_the_cloud_gives_its_models_their_full_size_also_when_it_has_no_balance_to_tell(server, http):
    server.on("/api/tags", listed("gpt-oss:120b"))
    server.on("/api/show", shown(131_072))
    server.on("/api/balance", reply({"error": "no balance"}, 404))
    (model,) = await Adapter().models(http, at(server, preset="ollama-cloud", key=KEY))
    assert model.context == 131_072 and model.loaded is None


async def as_stream(answer):
    yield await answer


# ---- loading and embedding ----


async def test_loading_asks_for_the_same_size_as_the_first_message(server, http):
    server.will(reply(O06[0]))
    await load(http, at(server), "qwen3")
    (loading,) = asked(server)
    assert loading["messages"] == [] and loading["stream"] is False
    first = await body_of(server, http)
    same = ("model", "options", "keep_alive", "shift")
    assert [loading[name] for name in same] == [first[name] for name in same]


async def test_a_model_in_the_cloud_needs_no_loading(server, http):
    await load(http, at(server), "gpt-oss:120b-cloud")
    await load(http, at(server, preset="ollama-cloud", key=KEY), "gpt-oss:120b")
    assert not server.received


async def test_loading_a_model_that_is_not_there_says_how_to_get_it(server, http):
    server.on("/api/show", reply({"error": "model 'qwen9' not found"}, 404))
    (error,) = await collect(as_stream(load(http, at(server), "qwen9")))
    assert error.kind == "unknown_model" and "ollama pull qwen9" in error.message


async def test_every_text_gets_its_vector(server, http):
    server.will(reply({"model": "embeddinggemma", "embeddings": [[0.1, -0.2], [0.3, 0.4]]}))
    vectors = await Adapter().embed(http, at(server), "embeddinggemma", ["one", "two"])
    assert vectors == [[0.1, -0.2], [0.3, 0.4]]
    assert server.request.path == "/api/embed"
    assert server.request.json == {
        "model": "embeddinggemma",
        "input": ["one", "two"],
        "truncate": False,
        "keep_alive": "30m",
    }


async def test_many_texts_are_embedded_in_groups_and_none_need_no_request(server, http):
    assert await Adapter().embed(http, at(server), "m", []) == []
    assert not server.received
    server.on("/api/embed", lambda one: reply({"embeddings": [[float(text)] for text in one.json["input"]]}))
    texts = [str(number) for number in range(130)]
    assert await Adapter().embed(http, at(server), "m", texts) == [[float(text)] for text in texts]
    assert len(server.received) == 3


@pytest.mark.parametrize("answer", [{"embeddings": [[0.1]]}, {"embeddings": [[0.1], []]}, {}, []])
async def test_a_missing_vector_is_an_error_and_not_a_wrong_match(server, http, answer):
    server.will(reply(answer))
    (error,) = await collect(as_stream(Adapter().embed(http, at(server), "m", ["one", "two"])))
    assert error.kind == "bad_response"


async def test_a_server_that_hangs_up_is_asked_again(server, http, no_waiting):
    server.will(NOTHING, ndjson(*O01))
    assert text_of(await ask(server, http)) == "Hello"


# ---- recordings and pictures ----


@pytest.mark.parametrize("base", ["", "/v1", "/api"])
async def test_recordings_go_to_the_address_that_ollama_copied(server, http, base):
    server.will(reply({"text": " Good morning. "}))
    written = await Adapter().transcribe(http, at(server, base=base), "gemma4", Recording(b"RIFF", "audio/wav"))
    assert (written.text, server.request.path) == ("Good morning.", "/v1/audio/transcriptions")


async def test_a_model_for_recordings_that_is_not_there_gets_the_same_advice_as_in_a_chat(server, http):
    server.will(reply({"error": "model 'gemma4' not found"}, 404))
    with pytest.raises(ProviderError, match="ollama pull gemma4"):
        await Adapter().transcribe(http, at(server), "gemma4", Recording(b"RIFF", "audio/wav"))


async def test_ollama_makes_no_pictures(server, http):
    with pytest.raises(ProviderError, match="Ollama cannot make pictures"):
        await Adapter().draw(http, at(server), Drawing(ModelInfo(id="z-image"), "A fox"))
    assert server.received == []
