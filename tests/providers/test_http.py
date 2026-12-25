"""The transport under every adapter: streams cut anywhere, refusals in every shape, trying again, keys."""

import asyncio
import gzip
import json
import logging
import ssl
from contextlib import aclosing
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx2
import pytest

from app.providers.base import Done, Learned, ProviderError, Target, TextDelta
from app.providers.http import (
    LOADING_TRIES,
    bearer,
    drain,
    get_json,
    interrupted,
    is_local,
    json_object,
    open_stream,
    post_json,
    read_events,
    read_lines,
    refusal,
    refusal_in_stream,
    whole_answer,
    without_refused,
)
from tests.providers.wire import KEY, NOTHING, Answer, collect, event, ndjson, reply, sse
from tests.stopwatch import is_quick

OPENAI = Target("c1", "OpenAI", "openai", "openai-responses", "https://api.openai.com/v1", "sk-abcdefghijklmnopqrxyz")
HTML = {"Content-Type": "text/html; charset=utf-8"}
SLOW_DOWN = {
    "error": {
        "message": "Your request rate increased too quickly. Please reduce the request rate and gradually "
        "increase it again.",
        "type": "rate_limit_error",
        "param": None,
        "code": "slow_down",
    }
}


TOO_MUCH = "The model server sent more at once than Podium can take in."


async def read(http, target) -> list:
    """What an adapter would see of a stream."""
    async with open_stream(http, target, target.base_url + "/chat", {"a": 1}, headers=bearer(target)) as response:
        return [event async for event in read_events(response)]


async def refused(request) -> ProviderError:
    with pytest.raises(ProviderError) as caught:
        await request
    return caught.value


# ---- lines ----


async def lines_of(server, http, *body) -> list[bytes]:
    server.will(Answer([*body], headers={"Content-Type": "application/x-ndjson"}))
    target = server.target()
    async with open_stream(http, target, target.base_url, {}, headers={}) as response:
        return [line async for line in read_lines(response)]


async def test_lines_end_only_at_line_feeds_and_carriage_returns(server, http, every_way):
    body = "a\u2028b\u2029c\u0085d\x0be\x0cf\x1cg\nh\r\ni\rj".encode()
    assert await lines_of(server, http, body) == ["a\u2028b\u2029c\u0085d\x0be\x0cf\x1cg".encode(), b"h", b"i", b"j"]


async def test_a_line_end_cut_in_half_is_one_line_end(server, http):
    assert await lines_of(server, http, b"a\r", b"\nb\r", b"c\r", b"\n") == [b"a", b"b", b"c"]


async def test_empty_lines_are_kept_and_nothing_is_made_up_at_the_end(server, http, every_way):
    assert await lines_of(server, http, b"a\n\n\r\nb\n") == [b"a", b"", b"", b"b"]
    assert await lines_of(server, http, b"a\r\r") == [b"a", b""]
    assert await lines_of(server, http) == []


async def test_a_line_of_megabytes_in_small_pieces_is_read_quickly(server, http):
    piece = b"x" * 16_000
    async with asyncio.timeout(3):
        lines = await lines_of(server, http, *[piece] * 500, b"\nshort\n")
    assert [len(line) for line in lines] == [8_000_000, 5]


# ---- events ----


async def events_of(server, http, *body: bytes) -> list[tuple[str, str]]:
    server.will(sse(*body))
    return [(event.name, event.data) for event in await read(http, server.target())]


async def test_comments_other_fields_a_missing_space_and_a_byte_order_mark_do_no_harm(server, http, every_way):
    body = (
        b"\xef\xbb\xbf: OPENROUTER PROCESSING\n\n:\n\nretry: 3000\nid: 7\nfoo: bar\n"
        b"data:{}\n\nevent:x\ndata:  y\n\ndata: [DONE] \n\n"
    )
    assert await events_of(server, http, body) == [("", "{}"), ("x", " y"), ("", "[DONE] ")]


async def test_an_event_can_have_several_data_lines(server, http, every_way):
    assert await events_of(server, http, b'data: {"a":\ndata: 1}\r\n\r\ndata: 2\r\r') == [("", '{"a":\n1}'), ("", "2")]


async def test_an_event_without_a_blank_line_after_it_still_counts(server, http, every_way):
    assert await events_of(server, http, b"event: a\ndata: 1\n\nevent: b\ndata: 2") == [("a", "1"), ("b", "2")]


async def test_events_without_data_are_left_out_and_their_name_is_forgotten(server, http, every_way):
    assert await events_of(server, http, b"event: ping\n\ndata: 1\n\n") == [("", "1")]


async def test_letters_cut_between_two_pieces_arrive_whole(server, http, every_way):
    assert await events_of(server, http, b"data: \xc3", b"\xa9\xf0\x9f", b"\x99\x82\n\n") == [("", "\u00e9\U0001f642")]


async def test_half_a_letter_at_the_end_of_a_cut_stream_is_no_crash(server, http, every_way):
    ((_, data),) = await events_of(server, http, b'data: {"a":"lo \xf0\x9f')
    assert json_object(data) is None


@pytest.mark.parametrize("body", [b"data: " + b"x" * 5000, b"data: x\n" * 1000])
async def test_a_line_or_an_event_without_an_end_does_not_fill_the_memory(server, http, monkeypatch, body):
    monkeypatch.setattr("app.providers.http.MOST_BYTES", 1000)
    server.will(Answer([body], headers={"Content-Type": "text/event-stream"}))
    error = await refused(read(http, server.target()))
    assert (error.kind, error.message) == ("bad_response", TOO_MUCH)


@pytest.mark.parametrize("status", [200, 400])
async def test_an_answer_that_unpacks_to_far_too_much_is_not_unpacked(server, http, monkeypatch, status):
    monkeypatch.setattr("app.providers.http.MOST_BYTES", 100_000)
    bomb = gzip.compress(b" " * 10_000_000)
    server.will(reply(bomb, status, headers={"Content-Encoding": "gzip"}))
    assert (await refused(read(http, server.target()))).message == TOO_MUCH


async def test_a_packed_answer_is_read_like_any_other(server, http):
    server.will(reply(gzip.compress(b'{"a":1}'), headers={"Content-Encoding": "gzip"}))
    target = server.target()
    assert await get_json(http, target, target.base_url, headers={}) == {"a": 1}


def test_only_json_objects_count_as_events():
    assert json_object('{"a": 1}') == {"a": 1}
    assert json_object(b'{"a": 1}') == {"a": 1}
    assert [json_object(text) for text in ("[DONE]", "1", "[1]", "", '{"a": 1')] == [None] * 5


# ---- streams that work ----


async def test_the_request_has_the_key_the_persons_headers_and_compact_json(server, http):
    server.will(sse("{}"))
    target = server.target(headers={"X-Team": "blue"})
    body = {"text": "\u00e9 \U0001f642"}
    async with open_stream(http, target, target.base_url + "/chat", body, headers=bearer(target)):
        pass
    request = server.request
    assert (request.method, request.path) == ("POST", "/v1/chat")
    assert request.body == '{"text":"\u00e9 \U0001f642"}'.encode()
    assert request.headers["content-type"] == "application/json"
    assert (request.headers["authorization"], request.headers["x-team"]) == (f"Bearer {KEY}", "blue")


def test_a_header_the_person_set_wins_over_the_key():
    target = Target("c", "X", "custom", "openai-chat", "http://x", key="k", headers={"authorization": "Basic abc"})
    assert bearer(target) == {"authorization": "Basic abc"}


def test_without_a_key_no_key_is_sent():
    assert bearer(Target("c", "X", "custom", "openai-chat", "http://x")) == {}


async def test_half_an_emoji_in_a_text_does_not_stop_the_request(server, http):
    server.will(sse("{}"))
    target = server.target()
    async with open_stream(http, target, target.base_url, {"text": "a\ud83d"}, headers={}):
        pass
    assert server.request.json == {"text": "a?"}


async def test_text_shows_up_while_the_server_is_still_writing(server, http):
    rest = asyncio.Event()
    server.will(sse("one", rest, "two"))
    target = server.target()
    async with (
        open_stream(http, target, target.base_url, {}, headers={}) as response,
        aclosing(read_events(response)) as events,
    ):
        assert (await anext(events)).data == "one"
        rest.set()
        assert (await anext(events)).data == "two"


async def test_a_second_request_uses_the_connection_of_the_first(server, http):
    server.will(sse("[DONE]"), sse("[DONE]"))
    target = server.target()
    for _ in range(2):
        async with (
            open_stream(http, target, target.base_url, {}, headers={}) as response,
            aclosing(read_events(response)) as events,
        ):
            await anext(events)
            await drain(events)
    assert server.connections == 1


async def test_a_server_that_does_not_end_its_stream_does_not_hold_up_the_reply(server, http):
    server.will(sse("[DONE]", asyncio.Event()))
    target = server.target()
    async with asyncio.timeout(3):  # the client itself gives up after five seconds
        async with (
            open_stream(http, target, target.base_url, {}, headers={}) as response,
            aclosing(read_events(response)) as events,
        ):
            await anext(events)
            await drain(events)


async def test_leaving_early_closes_the_connection_at_once(server, http):
    server.will(sse("one", asyncio.Event()))
    target = server.target()
    async with (
        open_stream(http, target, target.base_url, {}, headers={}) as response,
        aclosing(read_events(response)) as events,
    ):
        await anext(events)
    async with asyncio.timeout(5):
        await server.left.wait()


async def test_a_server_that_ignores_stream_gives_its_whole_answer(server, http):
    server.will(reply({"choices": []}))
    target = server.target()
    async with open_stream(http, target, target.base_url, {}, headers={}) as response:
        assert whole_answer(response) == {"choices": []}


async def test_a_stream_is_no_whole_answer(server, http):
    server.will(ndjson({"done": True}))
    target = server.target()
    async with open_stream(http, target, target.base_url, {}, headers={}) as response:
        assert whole_answer(response) is None
        assert [line async for line in read_lines(response)] == [b'{"done":true}']


async def test_an_error_field_that_is_null_is_no_error(server, http):
    server.will(reply({"error": None, "output": []}))
    target = server.target()
    async with open_stream(http, target, target.base_url, {}, headers={}) as response:
        assert whole_answer(response) == {"error": None, "output": []}


# ---- streams that break ----


async def test_a_connection_lost_in_the_middle_is_interrupted_and_not_tried_again(server, http, every_way):
    for end in ("cut", "reset"):
        server.will(sse("one", end=end))
        error = await refused(read(http, server.target()))
        assert (error.kind, error.message) == (
            "interrupted",
            "The connection to Testhost ended before the reply did. Try again.",
        )
    assert len(server.received) == 2


def impatient_client(silence: float) -> httpx2.AsyncClient:
    """It has the usual patience until it is connected, because only the silence after that is looked at."""
    return httpx2.AsyncClient(timeout=httpx2.Timeout(5, read=silence), trust_env=False)


async def test_silence_in_the_middle_is_interrupted(server):
    server.will(sse("one", asyncio.Event()))
    async with impatient_client(0.2) as impatient:
        error = await refused(read(impatient, server.target()))
    assert (error.kind, error.message) == ("interrupted", "Testhost went silent in the middle of the reply. Try again.")


async def test_comments_keep_a_slow_stream_alive(server):
    waiting = [piece for _ in range(12) for piece in (0.1, b": OPENROUTER PROCESSING\n\n")]
    server.will(sse(*waiting, "late"))
    async with impatient_client(1) as impatient:
        assert [event.data for event in await read(impatient, server.target())] == ["late"]


async def test_a_local_runtime_may_take_long_to_begin(server):
    server.will(sse("loaded", wait=1.2))
    async with impatient_client(1) as impatient:
        assert [event.data for event in await read(impatient, server.target())] == ["loaded"]


async def test_a_provider_on_the_internet_has_to_begin_in_time(server, monkeypatch):
    monkeypatch.setattr("app.providers.http.is_local", lambda _url: False)
    server.will(sse("late", wait=60.0))
    async with impatient_client(0.2) as impatient:
        error = await refused(read(impatient, server.target()))
    assert (error.kind, error.message) == ("network", "Testhost did not answer in time. Try again.")


def test_an_empty_stream_and_a_short_one_read_differently():
    assert interrupted(OPENAI, anything_came=False).message == "OpenAI sent nothing back. Try again."
    assert interrupted(OPENAI).kind == interrupted(OPENAI, anything_came=False).kind == "interrupted"


# ---- trying again ----


async def test_a_connection_dropped_before_the_first_byte_is_silently_made_again(server, http, no_waiting):
    server.will(NOTHING, sse("fine"))
    assert [event.data for event in await read(http, server.target())] == ["fine"]
    assert no_waiting == [0]


async def test_a_server_that_always_drops_the_connection_is_reported(server, http, no_waiting):
    server.will(NOTHING, NOTHING, NOTHING, NOTHING)
    error = await refused(read(http, server.target()))
    assert error.kind == "network"
    assert len(server.received) == 3


@pytest.mark.parametrize("status", [408, 409, 429, 500, 502, 503, 504, 529])
async def test_what_can_pass_by_itself_is_tried_twice_more_with_growing_pauses(server, http, no_waiting, status):
    server.will(*[reply({"error": "busy"}, status)] * 4)
    assert (await refused(read(http, server.target()))).status == status
    assert len(server.received) == 3
    assert 0.3 < no_waiting[0] <= 0.5 < no_waiting[1] <= 1


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 413, 422, 501])
async def test_what_cannot_pass_by_itself_is_not_tried_again(server, http, no_waiting, status):
    server.will(reply({"error": "no"}, status), sse("never"))
    assert (await refused(read(http, server.target()))).status == status
    assert len(server.received) == 1


async def test_the_wait_the_server_asks_for_is_kept(server, http, no_waiting):
    in_five_seconds = format_datetime(datetime.now(UTC) + timedelta(seconds=5), usegmt=True)
    server.will(
        reply(SLOW_DOWN, 429, headers={"retry-after-ms": "1200", "Retry-After": "7"}),
        reply(SLOW_DOWN, 429, headers={"Retry-After": in_five_seconds}),
        sse("fine"),
    )
    assert [event.data for event in await read(http, server.target())] == ["fine"]
    assert no_waiting == [1.2, pytest.approx(4.5, abs=0.6)]


async def test_a_long_wait_is_shown_and_not_sat_out(server, http, no_waiting):
    server.will(reply(SLOW_DOWN, 429, headers={"Retry-After": "3600"}))
    error = await refused(read(http, server.target()))
    assert (error.kind, error.retry_after) == ("rate_limit", 3600)
    assert error.message == "Testhost is getting more requests than it allows. Try again in 60 minutes."
    assert no_waiting == []


async def test_the_servers_own_word_on_trying_again_wins(server, http, no_waiting):
    server.will(reply({"error": "no"}, 500, headers={"x-should-retry": "false"}))
    assert (await refused(read(http, server.target()))).kind == "overloaded"
    server.will(reply({"error": "odd"}, 400, headers={"x-should-retry": "true"}), sse("fine"))
    assert len(await read(http, server.target())) == 1
    assert len(server.received) == 3


async def test_no_credit_is_never_tried_again(server, http, no_waiting):
    server.will(reply({"error": {"message": "Pay", "type": "insufficient_quota"}}, 429))
    assert (await refused(read(http, server.target()))).kind == "no_credit"
    assert no_waiting == []


async def test_a_model_that_is_still_loading_is_waited_for(server, http, no_waiting):
    loading = reply({"error": {"code": 503, "message": "Loading model", "type": "unavailable_error"}}, 503)
    server.will(*[loading] * 5, sse("ready"))
    assert [event.data for event in await read(http, server.target())] == ["ready"]
    assert no_waiting == [1] * 5


async def test_a_model_that_never_loads_is_reported_in_the_end(server, http, no_waiting, monkeypatch):
    monkeypatch.setattr("app.providers.http.LOADING_TRIES", 3)
    server.on("/v1/chat", reply({"error": {"message": "Loading model"}}, 503))
    assert (await refused(read(http, server.target()))).kind == "loading"
    assert LOADING_TRIES > len(server.received) == 4


async def test_an_error_with_a_good_status_is_an_error_and_tried_again(server, http, no_waiting):
    broken = reply({"error": {"message": "Provider returned error", "code": 502}})
    server.will(broken, broken, broken)
    error = await refused(read(http, server.target()))
    assert (error.kind, error.detail) == ("overloaded", "Provider returned error")
    assert len(server.received) == 3


# ---- no answer ----


async def test_a_local_runtime_that_is_off_is_named(http, no_waiting):
    target = Target("c", "Ollama", "ollama", "ollama", "http://127.0.0.1:9")
    error = await refused(read(http, target))
    assert error.kind == "not_running"
    assert error.message == "Nothing answers at 127.0.0.1:9. Start Ollama, then try again."
    assert no_waiting == []


async def test_a_provider_that_cannot_be_reached_is_a_network_problem(http, monkeypatch):
    monkeypatch.setattr("app.providers.http.is_local", lambda _url: False)
    error = await refused(read(http, Target("c", "Acme", "custom", "openai-chat", "http://127.0.0.1:9")))
    assert error.kind == "network"
    assert error.message.startswith("Podium could not reach Acme.")


@pytest.mark.parametrize("address", ["api.example.com/v1", "", "http://", "http://x:port"])
async def test_an_address_that_is_none_is_explained(http, address):
    error = await refused(read(http, Target("c", "Acme", "custom", "openai-chat", address)))
    assert error.kind == "network"
    assert error.message.startswith("The address of Acme")


@pytest.mark.parametrize("key", ["sk-secret-\u2026", "sk-secret-\nx"])
async def test_a_key_that_cannot_be_sent_is_refused_without_repeating_it(server, http, key):
    error = await refused(read(http, server.target(key=key)))
    assert error.kind == "bad_key"
    assert error.__cause__ is None, "its text repeats the key"
    assert "secret" not in error.message + error.detail


async def test_an_address_inside_the_network_is_explained_when_podium_is_hosted(server):
    from app.addresses import public_client

    async with public_client(trust_env=False) as hosted:
        error = await refused(read(hosted, server.target()))
    assert (error.kind, error.message) == (
        "network",
        "127.0.0.1 is inside the private network, so Podium does not open it.",
    )


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://127.0.0.1:11434", True),
        ("http://localhost:1234/v1", True),
        ("http://[::1]:8080", True),
        ("http://192.168.1.20:8000/v1", True),
        ("http://host.docker.internal:11434", True),
        ("http://ollama:11434", True),
        ("http://desk.local:1234", True),
        ("https://api.openai.com/v1", False),
        ("https://8.8.8.8/v1", False),
    ],
)
def test_an_address_is_local_when_it_leads_nowhere_near_the_internet(url, local):
    assert is_local(url) is local


# ---- answers from the wrong place ----


async def test_a_web_page_is_not_a_model_server(server, http):
    page = b"<!DOCTYPE html><html><head><title>Login</title></head><body>Sign in</body></html>"
    server.will(Answer([page], headers=HTML), Answer([page], headers=HTML))
    target = server.target()
    for request in (read(http, target), get_json(http, target, target.base_url, headers={})):
        error = await refused(request)
        assert (error.kind, error.detail) == ("bad_response", "Login")
        assert error.message == "The address of Testhost does not look like a model server. Check it in Settings."


async def test_a_redirect_is_shown_and_the_key_does_not_follow_it(server, http):
    server.will(Answer(status=302, headers={"Location": "https://elsewhere.example/v1/chat?key=1"}))
    error = await refused(read(http, server.target()))
    assert error.kind == "bad_response"
    text = "The address of Testhost moved to https://elsewhere.example/v1/chat. Change it in Settings."
    assert error.message == text


async def test_a_client_that_follows_redirects_does_not_do_so_here(server):
    server.will(Answer(status=307, headers={"Location": "/elsewhere"}), sse("never"))
    async with httpx2.AsyncClient(follow_redirects=True, trust_env=False) as eager:
        error = await refused(read(eager, server.target()))
    assert f"{server.url}/elsewhere" in error.message
    assert len(server.received) == 1


# ---- ordinary answers ----


async def test_json_is_fetched_with_its_query(server, http, every_way):
    server.will(reply({"data": [1]}))
    target = server.target()
    answer = await get_json(http, target, target.base_url + "/models", headers=bearer(target), params={"limit": 1000})
    assert answer == {"data": [1]}
    assert server.request.path == "/v1/models?limit=1000"
    assert server.request.headers["authorization"] == f"Bearer {KEY}"


async def test_json_with_another_label_is_read_all_the_same(server, http):
    server.will(Answer([b"[1, 2]"], headers={"Content-Type": "text/plain"}))
    target = server.target()
    assert await get_json(http, target, target.base_url, headers={}) == [1, 2]


async def test_json_is_posted(server, http):
    server.will(reply({"ok": True}))
    target = server.target()
    assert await post_json(http, target, target.base_url + "/embeddings", {"input": ["a"]}, headers={}) == {"ok": True}
    assert (server.request.method, server.request.json) == ("POST", {"input": ["a"]})


@pytest.mark.parametrize("answer", [b"hello", b"[" * 100_000])
async def test_something_else_than_json_is_not_a_model_server(server, http, answer):
    server.will(Answer([answer], headers={"Content-Type": "text/plain"}))
    target = server.target()
    error = await refused(get_json(http, target, target.base_url, headers={}))
    assert error.kind == "bad_response" and error.detail[:5] == answer.decode()[:5]


async def test_a_refused_get_says_why(server, http):
    server.will(reply({"error": "Unauthorized"}, 401))
    target = server.target()
    error = await refused(get_json(http, target, target.base_url, headers={}))
    assert (error.kind, error.status, error.detail) == ("bad_key", 401, "Unauthorized")


async def test_a_server_that_never_answers_is_given_up_on(server, http, no_waiting):
    server.will(reply({}, wait=5))
    target = server.target()
    error = await refused(get_json(http, target, target.base_url, headers={}, seconds=0.03))
    assert (error.kind, error.message) == ("network", "Testhost did not answer within 0.03 seconds.")
    assert len(server.received) == 1


async def test_a_list_from_a_server_that_is_loading_is_not_waited_for(server, http, no_waiting):
    server.will(reply({"error": {"message": "Loading model"}}, 503))
    target = server.target()
    assert (await refused(get_json(http, target, target.base_url, headers={}))).kind == "loading"
    assert no_waiting == []


async def test_an_answer_cut_in_the_middle_is_asked_for_again(server, http, no_waiting):
    server.will(reply({"data": []}, end="cut"), reply({"data": []}))
    target = server.target()
    assert await get_json(http, target, target.base_url, headers={}) == {"data": []}


async def test_a_refusal_that_never_ends_is_shown_by_its_status(server, http, monkeypatch):
    monkeypatch.setattr("app.providers.http.ANSWER_SECONDS", 0.05)
    server.will(Answer([b'{"error":', 60.0], status=401, headers={"Content-Type": "application/json"}))
    error = await refused(read(http, server.target()))
    assert (error.kind, error.detail) == ("bad_key", "")


async def test_a_chat_that_waits_for_a_free_connection_too_long_says_so(server, no_waiting):
    """Nothing is wrong with the internet connection then."""
    limits, timeout = httpx2.Limits(max_connections=1), httpx2.Timeout(2, pool=0.05)
    server.will(sse("first", 60.0))
    target = server.target()
    async with (
        httpx2.AsyncClient(timeout=timeout, limits=limits, trust_env=False) as http,
        open_stream(http, target, target.base_url, {}, headers={}),
    ):
        error = await refused(read(http, target))
    assert error.message == "Podium is waiting for too many answers at once. Try again when one of them is done."


@pytest.mark.parametrize(
    ("cause", "text"),
    [
        (ssl.SSLCertVerificationError("self-signed certificate"), "This computer does not trust the certificate of "),
        (ssl.SSLError("wrong version number"), "Testhost did not accept a connection over https."),
    ],
)
async def test_a_server_without_a_safe_connection_is_not_called_switched_off(server, cause, text):
    def refuse(_request):
        raise httpx2.ConnectError("") from cause

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(refuse)) as http:
        error = await refused(read(http, server.target()))
    assert error.kind == "network" and error.message.startswith(text)


async def test_a_proxy_that_refuses_is_named_as_the_reason(server):
    server.on("api.example.com:443", Answer(status=407))
    async with httpx2.AsyncClient(timeout=2, trust_env=False, proxy=server.url) as http:
        error = await refused(read(http, server.target(base_url="https://api.example.com/v1")))
    text = "The proxy of this computer did not let Podium through to Testhost. Check its settings."
    assert (error.kind, error.message) == ("network", text)


# ---- refusals, as the providers send them (E01 to E31 of the research notes) ----

REFUSALS = {
    "E01": (
        401,
        '{"error":{"message":"Incorrect API key provided: sk-abc***xyz.","type":"invalid_request_error","param":null,'
        '"code":"invalid_api_key"}}',
        "bad_key",
    ),
    "E02": (
        429,
        '{"error":{"message":"You exceeded your current quota.","type":"insufficient_quota","param":null,'
        '"code":"credit_balance_exhausted"}}',
        "no_credit",
    ),
    "E03": (429, json.dumps(SLOW_DOWN), "rate_limit"),
    "E06": (
        503,
        '{"error":{"message":"The model is temporarily overloaded. Please retry your request after a brief delay.",'
        '"type":"service_unavailable_error","param":null,"code":"server_is_overloaded"}}',
        "overloaded",
    ),
    "E07": (
        404,
        '{"error":{"message":"The model \'gpt-5-nano\' does not exist or you do not have access to it.",'
        '"type":"invalid_request_error","param":null,"code":"model_not_found"}}',
        "unknown_model",
    ),
    "E08": (
        400,
        '{"error":{"message":"Your input exceeds the context window of this model.","type":"invalid_request_error",'
        '"param":"input","code":"context_length_exceeded"}}',
        "context_too_long",
    ),
    "E09": (
        400,
        '{"error":{"message":"Unsupported parameter: \'temperature\' is not supported with this model.",'
        '"type":"invalid_request_error","param":"temperature","code":"unsupported_parameter"}}',
        "unsupported_parameter",
    ),
    "E10": (
        401,
        '{"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"},"request_id":"req_1"}',
        "bad_key",
    ),
    "E11": (
        402,
        '{"type":"error","error":{"type":"billing_error","message":"Your credit balance is too low to access the '
        'Anthropic API."},"request_id":"req_1"}',
        "no_credit",
    ),
    "E12": (
        529,
        '{"type":"error","error":{"type":"overloaded_error","message":"Overloaded"},"request_id":"req_1"}',
        "overloaded",
    ),
    "E13": (
        400,
        '{"type":"error","error":{"type":"invalid_request_error","message":"prompt is too long: 1000250 tokens > '
        '1000000 maximum"},"request_id":"req_1"}',
        "context_too_long",
    ),
    "E14": (
        429,
        '{"type":"error","error":{"type":"rate_limit_error","message":"You have reached your monthly spend limit.",'
        '"details":{"error_code":"enforced_spend_limit_reached"}},"request_id":"req_1"}',
        "no_credit",
    ),
    "E15": (
        400,
        '{"error":{"code":400,"message":"API key not valid. Please pass a valid API key.","status":"INVALID_ARGUMENT",'
        '"details":[{"@type":"type.googleapis.com/google.rpc.ErrorInfo","reason":"API_KEY_INVALID",'
        '"domain":"googleapis.com"}]}}',
        "bad_key",
    ),
    "E16": (
        429,
        '[{"error":{"code":429,"message":"You exceeded your current quota.","status":"RESOURCE_EXHAUSTED"}}]',
        "rate_limit",
    ),
    "E17": (404, '{"error":"model \'qwen9\' not found"}', "unknown_model"),
    "E18": (400, '{"error":"\\"gemma\\" does not support tools"}', "unsupported_parameter"),
    "E19": (
        400,
        '{"error":"the prompt is longer than the context length currently available to the model; shorten the prompt, '
        'adjust the context length in settings, or use a model with a longer context length"}',
        "context_too_long",
    ),
    "E20": (503, '{"error":"server busy, please try again.  maximum pending requests exceeded"}', "overloaded"),
    "E21": (503, '{"error":{"code":503,"message":"Loading model","type":"unavailable_error"}}', "loading"),
    "E22": (
        400,
        '{"error":{"code":400,"message":"request (9000 tokens) exceeds the available context size (4096 tokens), try '
        'increasing it","type":"exceed_context_size_error","n_prompt_tokens":9000,"n_ctx":4096}}',
        "context_too_long",
    ),
    "E23": (401, '{"error":"Unauthorized"}', "bad_key"),
    "E24": (
        400,
        '{"error":{"message":"Input length (9000) exceeds model\'s maximum context length (4096).",'
        '"type":"BadRequestError","param":null,"code":400}}',
        "context_too_long",
    ),
    "E25": (
        402,
        '{"error":{"code":402,"message":"Insufficient credits","metadata":{"error_type":"payment_required"}}}',
        "no_credit",
    ),
    "E26": (
        400,
        '{"code":"invalid-argument","error":"Model grok-4.20-0309-reasoning does not support parameter '
        'reasoningEffort."}',
        "unsupported_parameter",
    ),
    "E27": (
        422,
        '{"detail":[{"type":"extra_forbidden","loc":["body","top_k"],"msg":"Extra inputs are not permitted",'
        '"input":40}]}',
        "unsupported_parameter",
    ),
    "E28": (
        429,
        '{"object":"error","message":"Requests rate limit exceeded","type":"rate_limited","param":null,"code":"1300"}',
        "rate_limit",
    ),
    "E29": (
        400,
        '{"error":{"message":"The reasoning_content in the thinking mode must be passed back to the API.",'
        '"type":"invalid_request_error","param":null,"code":"invalid_request_error"}}',
        "invalid_request",
    ),
    "E30": (
        502,
        "<html><head><title>502 Bad Gateway</title></head><body>cloudflare</body></html>",
        "overloaded",
    ),
    "E31": (500, "", "overloaded"),
    "E32": (  # llama.cpp 13636. Waiting does not help there.
        501,
        '{"error":{"code":501,"message":"This server does not support embeddings. Start it with `--embeddings`",'
        '"type":"not_supported_error"}}',
        "invalid_request",
    ),
}


@pytest.mark.parametrize("case", REFUSALS)
def test_a_refusal_gets_the_right_kind_and_keeps_the_providers_words(case):
    status, body, kind = REFUSALS[case]
    error = refusal(OPENAI, status, {}, body.encode())
    assert (error.kind, error.status) == (kind, status)
    assert "OpenAI" in error.message or kind == "context_too_long"
    assert error.message.endswith(".") and "{" not in error.message
    assert not error.detail.startswith(("{", "[{", "<"))


@pytest.mark.parametrize(
    ("case", "field"),
    [("E09", "temperature"), ("E18", "tools"), ("E26", "reasoningEffort"), ("E27", "top_k"), ("E13", None)],
)
def test_a_refused_field_is_named(case, field):
    status, body, _ = REFUSALS[case]
    assert refusal(OPENAI, status, {}, body.encode()).param == field


@pytest.mark.parametrize(
    ("status", "text", "field"),
    [
        (400, "Unsupported value: 'temperature' does not support 0.7 with this model.", "temperature"),
        (400, "temperature: Extra inputs are not permitted", "temperature"),
        (400, '"gemma" does not support thinking', "thinking"),
        (
            500,
            "image input is not supported - hint: if this is unexpected, you may need to provide the mmproj",
            "image",
        ),
        (400, "This one does not support", None),
        # Seen live by models.dev at Mistral, Cerebras, Cohere and OpenAI.
        (400, "top_k sampling is not enabled for this model", "top_k"),
        (400, "property 'top_k' is unsupported", "top_k"),
        (422, "top_k is not supported", "top_k"),
        (400, "Extra inputs are not permitted, field: 'top_k'", "top_k"),
        (400, "Unknown parameter: 'top_k'.", "top_k"),
        (400, "Unrecognized request argument supplied: top_k", "top_k"),
        (400, "tool_choice is not supported for this model", "tool_choice"),
        (400, "tool use is not supported", "tool"),
        (400, "Function tools with reasoning_effort are not supported", "reasoning_effort"),
        (404, "No endpoints found that support tool use. To learn more about provider routing, visit: x", "tool"),
        (404, "No endpoints found that support image input", "image"),
        (404, "No endpoints found that can handle the requested parameters.", None),
        (400, 'reasoning_effort "x" is not supported by the chat template, supported levels: low', "reasoning_effort"),
        (400, "Your organization must be verified to generate reasoning summaries.", "reasoning summaries"),
        # Local servers that were started without something.
        (500, "tools param requires --jinja flag", "tools"),
        (400, '"auto" tool choice requires --enable-auto-tool-choice and --tool-call-parser to be set', "tool"),
    ],
)
def test_a_field_named_only_in_the_words_is_found(status, text, field):
    error = refusal(OPENAI, status, {}, json.dumps({"error": {"message": text}}).encode())
    assert (error.kind, error.param) == ("unsupported_parameter", field)


@pytest.mark.parametrize(
    ("status", "body", "kind", "detail"),
    [
        (403, {"message": "Not for you"}, "no_permission", "Not for you"),
        (413, {"error": {"type": "request_too_large", "message": "Too big"}}, "context_too_long", "Too big"),
        (
            400,
            {"error": {"message": "The input token count (1200000) exceeds the maximum number of tokens allowed."}},
            "context_too_long",
            "The input token count (1200000) exceeds the maximum number of tokens allowed.",
        ),
        (
            400,
            {"error": {"message": "input length and `max_tokens` exceed context limit: 188240 + 21333 > 200000"}},
            "context_too_long",
            "input length and `max_tokens` exceed context limit: 188240 + 21333 > 200000",
        ),
        (404, {"detail": "Not Found"}, "unknown_model", "Not Found"),
        (400, {"error": {"message": "No.", "code": "model_not_supported"}}, "unknown_model", "No."),
        (401, {"title": "Unauthorized", "status": 401, "detail": "Authentication failed"}, "bad_key", None),
        (400, {"errors": [{"message": "a"}, {"message": "b"}, {"message": "a"}]}, "invalid_request", "a; b"),
        (400, {"error": {"code": None, "message": None}}, "invalid_request", ""),
        (400, [], "invalid_request", ""),
        (400, "just text", "invalid_request", "just text"),
        (400, 7, "invalid_request", "7"),
        (299, {"x": 1}, "bad_response", ""),
    ],
)
def test_other_shapes_of_a_refusal_are_understood(status, body, kind, detail):
    error = refusal(OPENAI, status, {}, json.dumps(body).encode())
    assert error.kind == kind
    assert detail is None or error.detail == detail


@pytest.mark.parametrize(
    ("status", "text", "kind"),
    [
        (400, "Incorrect API key provided: xx***. You can obtain an API key from https://console.x.ai.", "bad_key"),
        (403, "Your newly created team doesn't have any credits or licenses yet.", "no_credit"),
        (429, "Insufficient balance or no resource package. Please recharge.", "no_credit"),
        (429, "Too many tokens, please wait before trying again.", "rate_limit"),
    ],
)
def test_a_wrong_key_no_money_and_a_limit_are_told_apart_by_the_words(status, text, kind):
    assert refusal(OPENAI, status, {}, json.dumps({"error": text}).encode()).kind == kind


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, {"code": "content_filter", "message": "The prompt triggered our content management policy."}),
        (403, {"code": 403, "message": 'This model requires moderation. Your input was flagged for "violence".'}),
        (200, {"code": "image_content_policy_violation", "message": "No."}),
        (200, {"code": "invalid_prompt", "message": "Your prompt was flagged."}),
    ],
)
def test_a_filter_is_not_mistaken_for_a_missing_right_or_a_busy_server(status, error):
    body = {"error": error}
    found = refusal_in_stream(OPENAI, body) if status == 200 else refusal(OPENAI, status, {}, json.dumps(body).encode())
    text = "The content filter of OpenAI refused this request. Change your message, or pick another model."
    assert (found.kind, found.message) == ("invalid_request", text)


def test_the_provider_behind_openrouter_is_heard():
    raw = json.dumps({"error": {"message": "This reads 8192 tokens.", "code": "context_length_exceeded"}})
    body = {"error": {"message": "Provider returned error", "code": 400, "metadata": {"raw": raw}}}
    error = refusal(OPENAI, 400, {}, json.dumps(body).encode())
    assert (error.kind, error.detail) == ("context_too_long", "This reads 8192 tokens.")


def test_googles_wait_in_the_body_counts_when_no_header_says_more():
    details = [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}]
    body = json.dumps({"error": {"code": 429, "message": "Quota", "details": details}}).encode()
    assert refusal(OPENAI, 429, {}, body).retry_after == 37
    assert refusal(OPENAI, 429, {"Retry-After": "5"}, body).retry_after == 5


@pytest.mark.parametrize(
    ("header", "seconds", "words"),
    [
        ("1", 1, "in 1 second."),
        ("40", 40, "in 40 seconds."),
        ("600", 600, "in 10 minutes."),
        ("86400", 86400, "in 24 hours."),
        ("0", 0, "in a moment."),
        ("-3", 0, "in a moment."),
        ("soon", None, "in a moment."),
        ("nan", None, "in a moment."),
        ("inf", None, "in a moment."),
        ("1e999", None, "in a moment."),
    ],
)
def test_the_wait_is_told_in_words(header, seconds, words):
    error = refusal(OPENAI, 429, {"retry-after": header}, b"")
    assert error.retry_after == seconds
    assert error.message.endswith(words)


def test_a_wait_until_a_date_that_has_passed_is_no_wait():
    assert refusal(OPENAI, 429, {"Retry-After": "Thu, 24 Dec 2020 10:00:05 GMT"}, b"").retry_after == 0


@pytest.mark.parametrize("zone", ["GMT", "+0000", "-0000", ""])
def test_a_wait_until_a_date_is_understood_with_and_without_a_zone(zone):
    moment = (datetime.now(UTC) + timedelta(minutes=10)).strftime("%a, %d %b %Y %H:%M:%S")
    assert refusal(OPENAI, 429, {"Retry-After": f"{moment} {zone}".strip()}, b"").message.endswith("in 10 minutes.")


def test_a_missing_key_is_asked_for():
    keyless = Target("c", "vLLM", "vllm", "openai-chat", "http://127.0.0.1:8000/v1")
    assert refusal(keyless, 401, {}, b"").message == "vLLM needs a key. Enter it in Settings."


def test_a_key_in_a_header_is_not_asked_for_again():
    target = Target("c", "Gate", "custom", "openai-chat", "https://x.example", headers={"Authorization": "Bearer abc"})
    assert refusal(target, 401, {}, b"").message == "Gate did not accept the key. Check it in Settings."


@pytest.mark.parametrize("words", ["Bad input: ", "x is not supported: "])
def test_a_provider_that_sends_a_picture_back_does_not_stop_podium(words):
    """The search for keys and names took minutes for one photo, and nothing else ran meanwhile."""
    body = json.dumps({"error": words + "iVBORw0KGgo" * 100_000}).encode()
    assert is_quick(lambda: refusal(OPENAI, 400, {}, body), 1)


def test_a_long_text_from_a_provider_is_cut():
    assert len(refusal(OPENAI, 500, {}, b"x" * 5000).detail) == 500


# ---- errors inside a stream ----


@pytest.mark.parametrize(
    ("error", "kind", "detail"),
    [
        ({"message": "an error was encountered", "type": "api_error", "code": None}, "overloaded", None),
        ({"code": 500, "message": "Compute error.", "type": "server_error"}, "overloaded", "Compute error."),
        ({"code": 502, "message": "Provider disconnected", "metadata": {}}, "overloaded", "Provider disconnected"),
        ({"error": {"message": "Rate limit reached", "code": "x"}, "status_code": 429}, "rate_limit", None),
        ({"code": "rate_limit_exceeded", "message": "Rate limit reached"}, "rate_limit", "Rate limit reached"),
        ({"code": "429", "message": "Slow down"}, "rate_limit", "Slow down"),
        ({"type": "overloaded_error", "message": "Overloaded"}, "overloaded", "Overloaded"),
        ({"code": "resource_exhausted", "message": "quota exceeded"}, "rate_limit", "quota exceeded"),
        ({"type": "authentication_error", "message": "no"}, "bad_key", "no"),
        ({"code": "context_length_exceeded", "message": "too long"}, "context_too_long", "too long"),
        ({"code": "invalid_image_format", "message": "odd"}, "invalid_request", "odd"),
        ({"code": "invalid_api_key", "type": "invalid_request_error", "message": "no"}, "bad_key", "no"),
        ({"code": "model_not_found", "type": "invalid_request_error", "message": "no"}, "unknown_model", "no"),
        ({"type": "invalid_request_error", "message": "odd"}, "invalid_request", "odd"),
        ("an error was encountered while running the model", "overloaded", None),
        ([{"error": {"code": 429, "message": "quota"}}], "rate_limit", "quota"),
        (None, "overloaded", ""),
    ],
)
def test_an_error_inside_a_stream_is_understood_without_a_status(error, kind, detail):
    found = refusal_in_stream(OPENAI, error)
    assert found.kind == kind
    assert detail is None or found.detail == detail


# ---- keys ----


@pytest.mark.parametrize(
    "text",
    [
        "Incorrect API key provided: sk-abcdefghijklmnopqrxyz. Get one at https://x.example.",
        "Incorrect API key provided: sk-abc***xyz.",
        "Incorrect API key provided: sk-abc*************xyz.",
        "Incorrect API key provided: sk-ab...rxyz.",
        "Incorrect API key provided: sk-\u2026",
        "Bearer sk-abcdefghijklmnopqrxyz is not known",
    ],
)
def test_the_key_and_its_parts_are_cut_out_of_the_providers_text(text):
    detail = refusal(OPENAI, 401, {}, json.dumps({"error": text}).encode()).detail
    assert "[key]" in detail
    assert "sk-" not in detail and "xyz" not in detail


def test_ordinary_stars_and_dots_stay():
    text = "**Note**: the model stopped... see below"
    assert refusal(OPENAI, 400, {}, json.dumps({"error": text}).encode()).detail == text


def test_secrets_in_other_headers_are_cut_out_too():
    target = Target("c", "Azure", "azure", "openai-responses", "https://x.example", headers={"api-key": "0123456789ab"})
    assert refusal(target, 401, {}, b'{"message":"key 0123456789ab is wrong"}').detail == "key [key] is wrong"


@pytest.mark.parametrize("text", ["sk-live-0123456789 is wrong", "sk-live-****6789 is wrong"])
def test_a_key_behind_the_word_bearer_in_a_header_is_cut_out_too(text):
    headers = {"Authorization": "Bearer sk-live-0123456789"}
    target = Target("c", "Gate", "custom", "openai-chat", "https://x.example", headers=headers)
    assert refusal(target, 401, {}, json.dumps({"error": text}).encode()).detail == "[key] is wrong"


async def test_no_key_reaches_the_log(server, http, no_waiting, caplog):
    caplog.set_level(logging.DEBUG)
    server.will(reply({"error": f"{KEY} is busy"}, 500), reply({"error": f"{KEY} is wrong"}, 401))
    await refused(read(http, server.target()))
    ours = [record.getMessage() for record in caplog.records if record.name.startswith("app.")]
    assert len(ours) == 1 and ours[0].startswith("Testhost: overloaded. Trying again in")


# ---- fields a model refuses ----


def refusing(*fields: str):
    """A model that answers only without the given fields, and names one after the other."""
    asked = []

    async def ask(left_out: frozenset[str]):
        asked.append(left_out)
        for name in fields:
            if name not in left_out:
                raise ProviderError("unsupported_parameter", "No", param=name)
        yield TextDelta("Hi")
        yield Done("stop")

    return ask, asked


def by_param(error: ProviderError) -> str | None:
    return error.param


async def test_a_refused_field_is_left_out_and_remembered_before_the_answer():
    ask, asked = refusing("temperature", "tools")
    events = await collect(without_refused([], ask, by_param))
    assert events == [Learned("temperature"), Learned("tools"), TextDelta("Hi"), Done("stop")]
    assert asked == [set(), {"temperature"}, {"temperature", "tools"}]


async def test_a_field_refused_before_is_not_sent_again():
    ask, asked = refusing("temperature")
    assert await collect(without_refused(["temperature"], ask, by_param)) == [TextDelta("Hi"), Done("stop")]
    assert asked == [{"temperature"}]


async def test_after_three_refused_fields_the_person_hears_about_it():
    ask, asked = refusing("a", "b", "c", "d")
    (error,) = await collect(without_refused([], ask, by_param))
    assert (error.kind, error.param) == ("unsupported_parameter", "d")
    assert len(asked) == 4


@pytest.mark.parametrize(
    "text",
    [
        "Unsupported value: 'effort' does not support 'low' with this model.",
        "No endpoints found that support image input",
        "image input is not supported - hint: if this is unexpected, you may need to provide the mmproj",
        "tools param requires --jinja flag",
    ],
)
async def test_what_can_be_different_next_time_is_not_remembered(text):
    """Another level, a server started another way: a field left out for good would be missing then without a word."""

    async def ask(left_out: frozenset[str]):
        if "effort" not in left_out:
            raise ProviderError("unsupported_parameter", "No", text, param="effort")
        yield Done("stop")

    assert await collect(without_refused([], ask, by_param)) == [Done("stop")]


async def test_a_refusal_of_something_that_was_not_sent_is_shown():
    ask, asked = refusing("messages")
    (error,) = await collect(without_refused([], ask, lambda _error: None))
    assert error.kind == "unsupported_parameter"
    assert len(asked) == 1


async def test_a_field_refused_again_although_it_was_left_out_does_not_loop():
    async def ask(_left_out):
        raise ProviderError("unsupported_parameter", "No", param="tools")
        yield

    (error,) = await collect(without_refused([], ask, by_param))
    assert error.kind == "unsupported_parameter"


async def test_nothing_is_asked_again_after_the_answer_began():
    asked = 0

    async def ask(_left_out):
        nonlocal asked
        asked += 1
        yield TextDelta("Hel")
        raise ProviderError("unsupported_parameter", "No", param="tools")

    text, error = await collect(without_refused([], ask, by_param))
    assert (text.text, error.kind, asked) == ("Hel", "unsupported_parameter", 1)


def test_events_are_written_like_the_providers_write_them():
    """The other tests rely on these bytes."""
    assert event({"a": "\u00e9"}) == 'data: {"a":"\u00e9"}\n\n'.encode()
    assert event("[DONE]", "end") == b"event: end\ndata: [DONE]\n\n"
