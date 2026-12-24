"""Pictures and recordings, against the bytes that OpenAI and those who copied it send."""

import base64
import json
import socket
from dataclasses import replace
from email import message_from_bytes

import pytest

from app.providers import openai_chat, openai_responses
from app.providers.base import Drawing, Drawn, Image, ModelInfo, ProviderError, Recording, Usage
from tests.providers.wire import KEY, Answer, reply

PNG = b"\x89PNG\r\n\x1a\nfox"
JPEG = b"\xff\xd8\xffhat"
ENCODED = base64.b64encode(PNG).decode()
PNG_URL = f"data:image/png;base64,{ENCODED}"
JPEG_URL = f"data:image/jpeg;base64,{base64.b64encode(JPEG).decode()}"
FOX = Drawing(ModelInfo(id="paint-1", kind="image"), "A fox in the snow")
WORDS = Recording(b"RIFF spoken", "audio/webm")
LIGHT = {"output_format": "webp", "output_compression": 90}  # asked of OpenAI itself. Copies may not know it
Adapter = openai_chat.Adapter


def form_of(request) -> dict[str, list]:
    """The fields of a form by name. A file is its name, its type and its contents."""
    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    fields: dict[str, list] = {}
    for part in message_from_bytes(head + request.body).get_payload():
        name, file_name = part.get_param("name", header="content-disposition"), part.get_filename()
        value = part.get_payload(decode=True)
        what = (file_name, part.get_content_type(), value) if file_name else value.decode()
        fields.setdefault(name, []).append(what)
    return fields


# ---- making a picture ----


@pytest.mark.parametrize("protocol", [openai_chat, openai_responses])
async def test_a_picture_comes_back_as_bytes_with_the_tokens_it_took(server, http, protocol):
    usage = {"input_tokens": 12, "input_tokens_details": {"cached_tokens": 4}, "output_tokens": 1056}
    server.will(reply({"created": 1, "data": [{"b64_json": ENCODED}], "output_format": "png", "usage": usage}))
    drawn = await protocol.Adapter().draw(http, server.target(), FOX)
    assert drawn.images == [Image(PNG, "image/png")]
    assert (drawn.usage.input, drawn.usage.cached, drawn.usage.output, drawn.usage.cost) == (12, 4, 1056, None)
    assert server.request.path == "/v1/images/generations"
    assert server.request.json == {"model": "paint-1", "prompt": "A fox in the snow"}
    assert server.request.headers["authorization"] == f"Bearer {KEY}"


@pytest.mark.parametrize(
    ("preset", "shape", "path", "sent"),
    [
        ("openai", "wide", "/v1/images/generations", {"size": "1536x1024", **LIGHT}),
        ("openai", None, "/v1/images/generations", LIGHT),
        ("custom", "tall", "/v1/images/generations", {"size": "1024x1536"}),
        ("xai", "tall", "/v1/images/generations", {"aspect_ratio": "2:3", "response_format": "b64_json"}),
        ("xai", None, "/v1/images/generations", {"response_format": "b64_json"}),
        (
            "together",
            "wide",
            "/v1/images/generations",
            {"width": 1536, "height": 1024, "response_format": "base64"},
        ),
        ("together", None, "/v1/images/generations", {"response_format": "base64"}),
        ("openrouter", "square", "/v1/images", {"aspect_ratio": "1:1"}),
    ],
)
async def test_the_shape_is_asked_for_in_the_providers_own_words(server, http, preset, shape, path, sent):
    server.will(reply({"data": [{"b64_json": ENCODED}]}))
    await Adapter().draw(http, server.target(preset=preset), replace(FOX, shape=shape))
    assert server.request.path == path
    assert server.request.json == {"model": "paint-1", "prompt": "A fox in the snow"} | sent


async def test_openrouter_names_the_type_and_the_price(server, http):
    row = {"b64_json": base64.b64encode(JPEG).decode(), "media_type": "image/jpeg"}
    server.will(reply({"data": [row], "usage": {"prompt_tokens": 9, "completion_tokens": 1290, "cost": 0.0387}}))
    drawn = await Adapter().draw(http, server.target(preset="openrouter"), FOX)
    assert drawn.images == [Image(JPEG, "image/jpeg")]
    assert (drawn.usage.input, drawn.usage.output, drawn.usage.cost) == (9, 1290, 0.0387)


async def test_xai_names_no_tokens_but_says_the_price(server, http):
    server.will(reply({"data": [{"b64_json": ENCODED}], "usage": {"cost_in_usd_ticks": 200_000_000}}))
    drawn = await Adapter().draw(http, server.target(preset="xai"), FOX)
    assert drawn.usage == Usage(cost=0.02)


async def test_half_an_emoji_in_the_wish_does_not_stop_it(server, http):
    server.will(reply({"data": [{"b64_json": ENCODED}]}), reply({"data": [{"b64_json": ENCODED}]}))
    wish = replace(FOX, prompt="A fox \ud83e")
    await Adapter().draw(http, server.target(), wish)
    await Adapter().draw(http, server.target(), replace(wish, given=[Image(PNG, "image/png")]))
    assert server.received[0].json["prompt"] == "A fox ?"
    assert form_of(server.received[1])["prompt"] == ["A fox ?"]


# ---- changing pictures ----


async def test_a_picture_to_change_goes_out_as_a_form(server, http):
    server.will(reply({"data": [{"b64_json": ENCODED}]}))
    wish = replace(FOX, prompt="Give it a red hat", shape="square", given=[Image(PNG, "image/png")])
    drawn = await Adapter().draw(http, server.target(), wish)
    assert drawn.images == [Image(PNG, "image/png")]
    assert server.request.path == "/v1/images/edits"
    assert form_of(server.request) == {
        "model": ["paint-1"],
        "prompt": ["Give it a red hat"],
        "size": ["1024x1024"],
        "image": [("picture-1.png", "image/png", PNG)],
    }


async def test_openai_is_asked_for_a_light_picture_when_it_changes_one_too(server, http):
    server.will(reply({"data": [{"b64_json": ENCODED}]}))
    await Adapter().draw(http, server.target(preset="openai"), replace(FOX, given=[Image(PNG, "image/png")]))
    sent = form_of(server.request)
    assert (sent["output_format"], sent["output_compression"]) == (["webp"], ["90"])


async def test_several_pictures_come_as_a_list(server, http):
    server.will(reply({"data": [{"b64_json": ENCODED}]}))
    wish = replace(FOX, given=[Image(PNG, "image/png"), Image(JPEG, "image/jpeg")])
    await Adapter().draw(http, server.target(), wish)
    assert form_of(server.request)["image[]"] == [
        ("picture-1.png", "image/png", PNG),
        ("picture-2.jpeg", "image/jpeg", JPEG),
    ]


@pytest.mark.parametrize(
    ("preset", "path", "one", "two"),
    [
        (
            "xai",
            "/v1/images/edits",
            {"image": {"url": PNG_URL, "type": "image_url"}},
            {"images": [{"url": PNG_URL, "type": "image_url"}, {"url": JPEG_URL, "type": "image_url"}]},
        ),
        (
            "openrouter",
            "/v1/images",
            {"input_references": [{"type": "image_url", "image_url": {"url": PNG_URL}}]},
            {
                "input_references": [
                    {"type": "image_url", "image_url": {"url": PNG_URL}},
                    {"type": "image_url", "image_url": {"url": JPEG_URL}},
                ]
            },
        ),
    ],
)
async def test_some_take_the_pictures_inside_the_request(server, http, preset, path, one, two):
    server.will(reply({"data": [{"b64_json": ENCODED}]}), reply({"data": [{"b64_json": ENCODED}]}))
    pictures = [Image(PNG, "image/png"), Image(JPEG, "image/jpeg")]
    for given, expected in ((pictures[:1], one), (pictures, two)):
        await Adapter().draw(http, server.target(preset=preset), replace(FOX, given=given))
        assert server.received[-1].path == path
        assert expected.items() <= server.received[-1].json.items()


async def test_together_changes_one_picture_and_says_so_when_there_are_more(server, http):
    server.will(reply({"data": [{"b64_json": ENCODED}]}))
    one = replace(FOX, given=[Image(PNG, "image/png")])
    await Adapter().draw(http, server.target(preset="together"), one)
    assert server.request.json["image_url"] == PNG_URL
    with pytest.raises(ProviderError, match="one picture at a time"):
        await Adapter().draw(http, server.target(preset="together"), replace(one, given=one.given * 2))


async def test_zai_only_makes_new_pictures_and_says_so(server, http):
    with pytest.raises(ProviderError, match="can only make new pictures"):
        await Adapter().draw(http, server.target(preset="zai"), replace(FOX, given=[Image(PNG, "image/png")]))
    assert server.received == []
    server.will(reply({"data": [{"b64_json": ENCODED}]}))
    await Adapter().draw(http, server.target(preset="zai"), replace(FOX, shape="wide"))
    assert server.request.json == {"model": "paint-1", "prompt": "A fox in the snow", "size": "1536x1024"}


# ---- what comes back ----


async def test_a_picture_behind_an_address_is_fetched_with_the_key_of_its_server(server, http):
    server.on("/v1/images/generations", reply({"data": [{"url": f"{server.url}/made/fox.png"}]}))
    server.on("/made/fox.png", Answer([PNG], headers={"Content-Type": "image/png"}))
    drawn = await Adapter().draw(http, server.target(), FOX)
    assert drawn.images == [Image(PNG, "image/png")]
    assert server.received[-1].headers["authorization"] == f"Bearer {KEY}"


async def test_the_key_does_not_go_to_another_server(server, http):
    """The same server under its other name, which is another place for whoever holds the key."""
    elsewhere = f"http://localhost:{server.port}/fox.png"
    server.on("/v1/images/generations", reply({"data": [{"url": elsewhere}]}))
    server.on("/fox.png", Answer([PNG], headers={"Content-Type": "image/png"}))
    drawn = await Adapter().draw(http, server.target(), FOX)
    assert drawn.images == [Image(PNG, "image/png")]
    assert "authorization" not in server.received[-1].headers


@pytest.fixture
def far_away(monkeypatch) -> None:
    """As if the provider were on the internet, with nothing in between."""
    monkeypatch.setattr("app.providers.openai_media.is_local", lambda _url: False)
    monkeypatch.setattr("app.providers.openai_media.getproxies", dict)


@pytest.mark.parametrize(
    "address",
    [
        "file:///etc/passwd",
        "http://192.168.0.1/reboot",
        "http://localhost:{port}/x.png",
        "http://router.example:{port}/x.png",  # a name of the internet that leads to this computer
        "http://[",
        "fox.png",
    ],
)
async def test_a_provider_on_the_internet_cannot_point_into_this_network(server, http, address, far_away, monkeypatch):
    def look_up(*_asked, **_more):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", server.port))]

    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    server.on("/v1/images/generations", reply({"data": [{"url": address.format(port=server.port)}]}))
    server.on("/x.png", Answer([PNG], headers={"Content-Type": "image/png"}))
    with pytest.raises(ProviderError, match="made a picture, but Podium could not fetch it") as caught:
        await Adapter().draw(http, server.target(), FOX)
    assert caught.value.kind == "bad_response"
    assert len(server.received) == 1


async def test_where_only_a_proxy_leads_out_a_picture_goes_through_it_too(server, http, far_away, monkeypatch):
    """The client for models has the proxy. The careful one looks names up by itself, which is useless there."""
    monkeypatch.setattr("app.providers.openai_media.getproxies", lambda: {"http": "http://proxy.example:3128"})
    lead_here = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", server.port))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_asked, **_more: lead_here)
    server.on("/v1/images/generations", reply({"data": [{"url": f"http://pictures.example:{server.port}/fox.png"}]}))
    server.on("/fox.png", Answer([PNG], headers={"Content-Type": "image/png"}))
    assert (await Adapter().draw(http, server.target(), FOX)).images == [Image(PNG, "image/png")]


async def test_a_picture_that_moved_is_followed_without_the_key(server, http):
    """Many keep pictures in a store somewhere else, and only say so when they are asked for one."""
    elsewhere = f"http://localhost:{server.port}/store/fox.png?signature=abc"
    server.on("/v1/images/generations", reply({"data": [{"url": f"{server.url}/made/fox.png"}]}))
    server.on("/made/fox.png", Answer(status=302, headers={"Location": elsewhere}))
    server.on("/store/fox.png", Answer([PNG], headers={"Content-Type": "image/png"}))
    target = server.target(headers={"x-api-key": "a secret of the person"})
    drawn = await Adapter().draw(http, target, FOX)
    assert drawn.images == [Image(PNG, "image/png")]
    asked, moved, found = server.received
    assert moved.headers["authorization"] == f"Bearer {KEY}" and moved.headers["x-api-key"]
    assert found.path == "/store/fox.png?signature=abc"
    assert not {"authorization", "x-api-key"} & found.headers.keys()


async def test_a_picture_that_moves_without_end_is_given_up(server, http):
    server.on("/v1/images/generations", reply({"data": [{"url": f"{server.url}/fox.png"}]}))
    server.on("/fox.png", Answer(status=302, headers={"Location": "/fox.png"}))
    with pytest.raises(ProviderError, match="could not fetch it"):
        await Adapter().draw(http, server.target(), FOX)
    assert len(server.received) < 10


@pytest.mark.parametrize(
    "answer",
    [
        reply({"error": "This link has expired"}, 403),
        Answer([b"<html><title>This link has expired</title>"], headers={"Content-Type": "text/html"}),
    ],
)
async def test_a_picture_that_is_gone_is_not_blamed_on_the_settings(server, http, answer):
    server.on("/v1/images/generations", reply({"data": [{"url": f"{server.url}/fox.png"}]}))
    server.on("/fox.png", answer)
    with pytest.raises(ProviderError, match="Testhost made a picture, but Podium could not fetch it") as caught:
        await Adapter().draw(http, server.target(), FOX)
    assert "Settings" not in caught.value.message and "expired" in caught.value.detail


async def test_one_picture_that_cannot_be_fetched_does_not_cost_the_others(server, http):
    server.on("/v1/images/generations", reply({"data": [{"url": f"{server.url}/gone.png"}, {"b64_json": ENCODED}]}))
    server.on("/gone.png", reply({"error": "Not found"}, 404))
    assert (await Adapter().draw(http, server.target(), FOX)).images == [Image(PNG, "image/png")]


@pytest.mark.parametrize("row", [{"url": PNG_URL}, {"b64_json": PNG_URL}])
async def test_a_picture_can_come_as_a_data_address(server, http, row):
    server.will(reply({"data": [row]}))
    assert (await Adapter().draw(http, server.target(), FOX)).images == [Image(PNG, "image/png")]


@pytest.mark.parametrize(
    "answer",
    [
        {"data": []},
        {"data": None},
        {},
        [],
        {"data": [{"b64_json": "x"}]},
        {"data": [{"revised_prompt": "A fox"}]},
        {"data": [None]},
        {"data": [{"b64_json": "", "respect_moderation": False}]},
        {"data": 1},
        {"data": [{"b64_json": 1, "url": ["x"]}]},
        {"data": [{"b64_json": "\u00e4"}]},
    ],
)
async def test_an_answer_without_a_picture_is_an_error(server, http, answer):
    server.will(reply(answer))
    with pytest.raises(ProviderError, match="Testhost answered without a picture") as caught:
        await Adapter().draw(http, server.target(), FOX)
    assert caught.value.kind == "bad_response"


@pytest.mark.parametrize(
    "usage",
    [
        [],
        {"input_tokens": "12", "output_tokens": None, "input_tokens_details": [4]},
        {"input_tokens": -1, "output_tokens": float("nan"), "cost": float("nan")},
        {"cost": -1, "input_tokens_details": {"cached_tokens": "x"}},
        {"cost": True},
    ],
)
async def test_a_picture_is_not_lost_over_a_strange_count_of_tokens(server, http, usage):
    server.will(reply({"data": [{"b64_json": ENCODED, "media_type": 5}], "usage": usage}))
    drawn = await Adapter().draw(http, server.target(), FOX)
    assert drawn == Drawn([Image(PNG, "image/png")], Usage())


async def test_a_refusal_keeps_the_words_of_the_provider(server, http):
    told = "Your request was rejected by the safety system."
    server.will(reply({"error": {"message": told, "type": "image_generation_user_error", "param": None}}, 400))
    with pytest.raises(ProviderError) as caught:
        await Adapter().draw(http, server.target(), replace(FOX, given=[Image(PNG, "image/png")]))
    assert told in caught.value.detail


async def test_a_form_is_sent_again_when_the_server_is_busy(server, http, no_waiting):
    server.will(reply({"error": {"message": "Overloaded"}}, 503), reply({"data": [{"b64_json": ENCODED}]}))
    await Adapter().draw(http, server.target(), replace(FOX, given=[Image(PNG, "image/png")]))
    first, second = (form_of(request) for request in server.received)
    assert first == second


# ---- recordings ----


@pytest.mark.parametrize("protocol", [openai_chat, openai_responses])
async def test_a_recording_becomes_text(server, http, protocol):
    usage = {"type": "tokens", "input_tokens": 40, "output_tokens": 7, "total_tokens": 47}
    server.will(reply({"text": " Guten Morgen, Podium. ", "usage": usage}))
    written = await protocol.Adapter().transcribe(http, server.target(), "listen-1", WORDS)
    assert (written.text, written.usage.input, written.usage.output) == ("Guten Morgen, Podium.", 40, 7)
    assert server.request.path == "/v1/audio/transcriptions"
    assert form_of(server.request) == {
        "model": ["listen-1"],
        "file": [("recording.webm", "audio/webm", b"RIFF spoken")],
    }
    assert server.request.headers["authorization"] == f"Bearer {KEY}"


async def test_xai_has_an_address_of_its_own_for_recordings(server, http):
    server.will(reply({"text": "Hello", "duration": 1.2}))
    written = await Adapter().transcribe(http, server.target(preset="xai"), "listen-1", WORDS)
    assert (written.text, server.request.path) == ("Hello", "/v1/stt")


async def test_cohere_wants_to_hear_about_the_language_and_has_no_copy_of_openais_address(server, http):
    server.will(reply({"text": "Hello"}))
    target = server.target("/compatibility/v1", preset="cohere")
    written = await Adapter().transcribe(http, target, "cohere-transcribe-2.0", WORDS)
    assert (written.text, server.request.path) == ("Hello", "/v2/audio/transcriptions")
    sent = form_of(server.request)
    assert (sent["model"], sent["language"]) == (["cohere-transcribe-2.0"], ["auto"])


@pytest.mark.parametrize("usage", [{"type": "duration", "seconds": 3}, None, "none", {"input_tokens": None}])
async def test_models_that_are_paid_by_the_minute_count_no_tokens(server, http, usage):
    server.will(reply({"text": "", "usage": usage}))
    written = await Adapter().transcribe(http, server.target(), "listen-1", WORDS)
    assert (written.text, written.usage.input, written.usage.output, written.usage.cost) == ("", 0, 0, None)


@pytest.mark.parametrize("mime", ["audio/x-wav", "audio/wav"])
async def test_the_name_of_the_file_tells_what_is_in_it(server, http, mime):
    server.will(reply({"text": "Hello"}))
    await Adapter().transcribe(http, server.target(), "listen-1", Recording(b"RIFF", mime))
    assert form_of(server.request)["file"][0][0] == "recording.wav"


@pytest.mark.parametrize("answer", [{}, [], {"text": None}, {"text": 7}, "Hello"])
async def test_an_answer_without_text_is_an_error(server, http, answer):
    server.will(reply(json.dumps(answer).encode()))
    with pytest.raises(ProviderError, match="did not write the recording down"):
        await Adapter().transcribe(http, server.target(), "listen-1", WORDS)
