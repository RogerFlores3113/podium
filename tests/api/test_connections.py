"""Connections over HTTP: what can be added, what is asked before it is saved, and what never leaves Podium."""

import asyncio
import json
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from app import appkey, config, providers
from app.auth import Identity, ensure_user, new_guest
from app.errors import Problem
from app.models import Connection
from app.providers import adapter_for, discovery
from app.providers.base import ModelInfo, Price, ProviderError, Reasoning
from app.providers.catalog import known
from app.providers.model_lists import MOST_MODELS
from app.providers.presets import PRESETS
from app.services import connections
from app.services.user_settings import ModelRef
from tests.providers.wire import ModelServer, reply

# For tests that say nothing about storing. On a second database they would only do the same again.
one_database = pytest.mark.parametrize("db", ["sqlite"], indirect=True)

KEY = "sk-proj-0123456789-abcdefgh-wxyz"
OTHER_KEY = "sk-proj-9876543210-hgfedcba-9876"
REFUSED = ProviderError("bad_key", "OpenAI refused the key.", "Incorrect API key provided")
NO_PAGE = ProviderError("unknown_model", "Test does not offer this model.", "Not Found", status=404)


class Provider:
    """Stands in for every adapter and notes who was asked. `answer` is a list of models or an error,
    `at` holds other answers for some addresses."""

    def __init__(self):
        self.answer = [ModelInfo(id="gpt-6-luna"), ModelInfo(id="text-embedding-3-small"), ModelInfo(id="gpt-6.2-sol")]
        self.at = {}
        self.asked = []
        self.wait = None

    async def models(self, _http, target):
        self.asked.append(target)
        if self.wait:
            await self.wait.wait()
        answer = self.at.get(target.base_url, self.answer)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture(autouse=True)
def provider(monkeypatch):
    provider = Provider()
    monkeypatch.setattr(connections, "adapter_for", lambda _protocol: provider)
    return provider


@pytest.fixture
def add(client):
    """Adds a connection and gives back the answer, which has to be a success."""

    async def add(**fields):
        answer = await client.post("/api/connections", json={"preset": "openai", "key": KEY} | fields)
        assert answer.status_code == 201, answer.text
        return answer.json()

    return add


async def refusal(request, status=422):
    answer = await request
    assert answer.status_code == status, answer.text
    return answer.json()["error"]


async def listed(client):
    return (await client.get("/api/connections")).json()


def ids(connection):
    return [model["id"] for model in connection["models"]]


@one_database
async def test_every_route_needs_a_session(visitor):
    one = f"/api/connections/{uuid.uuid4()}"
    for method, path in [
        ("GET", "/api/presets"),
        ("GET", "/api/connections"),
        ("GET", "/api/connections/detect"),
        ("POST", "/api/connections"),
        ("PATCH", one),
        ("DELETE", one),
        ("POST", f"{one}/refresh"),
        ("POST", f"{one}/load"),
    ]:
        assert (await visitor.request(method, path, json={"model_id": "x"})).status_code == 401, path


# ---- presets ----


@one_database
async def test_presets_come_with_what_is_needed_to_add_them(client):
    presets = (await client.get("/api/presets")).json()
    assert [preset["id"] for preset in presets] == list(PRESETS)
    assert presets[0] == {
        "id": "openai",
        "name": "OpenAI",
        "protocol": "openai-responses",
        "base_url": "https://api.openai.com/v1",
        "address_example": "",
        "local": False,
        "key": "needed",
        "key_url": "https://platform.openai.com/api-keys",
        "key_prefixes": ["sk-svcacct-", "sk-proj-"],
        "key_env": ["OPENAI_API_KEY"],
    }


# ---- adding ----


async def test_a_preset_and_a_key_are_enough(client, add, provider):
    added = await add()
    assert (added["name"], added["protocol"], added["base_url"]) == (
        "OpenAI",
        "openai-responses",
        "https://api.openai.com/v1",
    )
    assert (added["has_key"], added["key_hint"], added["local"], added["enabled"]) == (True, "wxyz", False, True)
    assert added["models_at"]
    [asked] = provider.asked
    assert (asked.id, asked.key, asked.base_url) == (added["id"], KEY, "https://api.openai.com/v1")
    assert await listed(client) == [added]


async def test_models_come_with_what_the_catalog_knows_the_suggested_one_first(add):
    added = await add()
    assert ids(added) == ["gpt-6.2-sol", "gpt-6-luna", "text-embedding-3-small"]
    suggested = added["models"][0]
    assert suggested["name"] == "GPT-6.2 Sol" and suggested["price"]["input"] > 0 and suggested["reasoning"]["efforts"]
    assert added["models"][2]["kind"] == "embedding"


async def test_what_is_not_known_is_left_out_of_the_answer(add, provider):
    provider.answer = [ModelInfo(id="never-heard-of")]
    [model] = (await add())["models"]
    assert model == {"id": "never-heard-of", "name": "never-heard-of", "kind": "chat", "web_search": False, "note": ""}


async def test_the_key_can_be_read_nowhere(client, add, runtime, caplog):
    caplog.set_level("DEBUG")
    added = await add(headers={"X-Team": "secret-of-the-team"})
    answers = json.dumps([added, await listed(client)])
    async with runtime.db.read() as session:
        row = (await session.execute(text("SELECT * FROM connections"))).one()
    for secret in (KEY, "secret-of-the-team"):
        assert secret not in answers + caplog.text
        assert secret.encode() not in b"".join(str(value).encode() for value in row if not isinstance(value, bytes))
        assert not any(secret.encode() in value for value in row if isinstance(value, bytes | memoryview))
    assert added["header_names"] == ["X-Team"]


async def test_nothing_is_saved_when_the_provider_refuses(client, provider):
    provider.answer = REFUSED
    error = await refusal(client.post("/api/connections", json={"preset": "openai", "key": KEY}))
    assert error == {
        "kind": "bad_key",
        "message": "OpenAI refused the key.",
        "detail": "Incorrect API key provided",
    }
    assert await listed(client) == []


async def test_a_person_who_knows_better_can_save_it_anyway(client, add, provider):
    provider.answer = ProviderError("network", "Podium could not reach OpenAI.", "timeout")
    added = await add(save_anyway=True)
    assert added["last_error"] == {
        "kind": "network",
        "message": "Podium could not reach OpenAI.",
        "detail": "timeout",
    }
    assert "models_at" not in added
    assert ids(added)[0] == "gpt-6.2-sol" and len(ids(added)) == len(known("openai"))
    provider.answer = [ModelInfo(id="gpt-6-luna")]
    refreshed = (await client.post(f"/api/connections/{added['id']}/refresh")).json()
    assert ids(refreshed) == ["gpt-6-luna"] and "last_error" not in refreshed


async def test_a_provider_without_a_list_offers_what_the_catalog_knows(add, provider):
    provider.answer = []
    added = await add(preset="perplexity", key="pplx-0123456789")
    assert added["models_at"] and len(ids(added)) == len(known("perplexity")) > 0


async def test_a_runtime_without_models_offers_none(add, provider):
    provider.answer = []
    assert (await add(preset="ollama", key=None))["models"] == []


async def test_a_local_runtime_needs_no_key(add, provider):
    added = await add(preset="ollama", key=None)
    assert (added["local"], added["has_key"], added["key_hint"]) == (True, False, "")
    assert provider.asked[0].key == ""


@one_database
async def test_a_provider_that_needs_a_key_is_not_asked_without_one(client, provider):
    error = await refusal(client.post("/api/connections", json={"preset": "openrouter", "key": "  "}))
    assert error["kind"] == "bad_key" and "OpenRouter" in error["message"]
    assert provider.asked == []


async def test_a_key_of_another_company_is_not_sent(client, add, provider):
    body = {"preset": "openai", "key": "sk-ant-0123456789"}
    error = await refusal(client.post("/api/connections", json=body))
    assert error["kind"] == "bad_key" and "Anthropic" in error["message"]
    assert provider.asked == []
    connection = await add()
    await refusal(client.patch(f"/api/connections/{connection['id']}", json={"key": "sk-ant-0123456789"}))
    assert [asked.key for asked in provider.asked] == [KEY]


async def test_a_key_of_another_company_in_the_environment_is_not_sent_either(client, add, provider, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-or-v1-0123456789")
    body = {"preset": "openai", "key_env": "OPENAI_API_KEY"}
    error = await refusal(client.post("/api/connections", json=body))
    assert error["kind"] == "bad_key" and "OpenRouter" in error["message"] and "sk-or" not in str(error)
    assert provider.asked == []
    connection = await add()
    await refusal(client.patch(f"/api/connections/{connection['id']}", json={"key_env": "OPENAI_API_KEY"}))
    assert [asked.key for asked in provider.asked] == [KEY]


@one_database
async def test_a_gateway_may_take_the_key_of_any_company(add, provider):
    await add(preset="custom", base_url="https://gateway.example.com/v1", key="sk-ant-0123456789")
    assert provider.asked[0].key == "sk-ant-0123456789"


async def test_a_key_from_the_environment_is_read_every_time_and_never_stored(client, add, provider, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    added = await add(key=None, key_env="OPENAI_API_KEY")
    assert (added["has_key"], added["key_env"], added["key_hint"]) == (True, "OPENAI_API_KEY", "")
    monkeypatch.setenv("OPENAI_API_KEY", OTHER_KEY)
    await client.post(f"/api/connections/{added['id']}/refresh")
    assert [asked.key for asked in provider.asked] == [KEY, OTHER_KEY]


@one_database
async def test_a_variable_that_is_not_set_is_named(client, provider):
    error = await refusal(client.post("/api/connections", json={"preset": "openai", "key_env": "NOT_SET_API_KEY"}))
    assert error["kind"] == "key_missing" and "NOT_SET_API_KEY" in error["message"]
    assert provider.asked == []


@one_database
@pytest.mark.parametrize(
    ("typed", "protocol", "address"),
    [
        ("  https://example.com/v1/ ", "openai-chat", "https://example.com/v1"),
        ("https://Example.com/v1/chat/completions", "openai-chat", "https://example.com/v1"),
        ("https://example.com/v1/responses/", "openai-responses", "https://example.com/v1"),
        ("https://example.com/v1/messages", "anthropic", "https://example.com/v1"),
        ("http://localhost:11434/api/chat", "ollama", "http://localhost:11434"),
        ("https://example.com/openai/v1?api-version=preview#top", "openai-responses", "https://example.com/openai/v1"),
        ("http://192.168.1.9:8000/v1", "openai-chat", "http://192.168.1.9:8000/v1"),
    ],
)
async def test_an_address_is_tidied(add, typed, protocol, address):
    assert (await add(preset="custom", base_url=typed, protocol=protocol))["base_url"] == address


@one_database
@pytest.mark.parametrize(
    "typed",
    [None, "", "example.com/v1", "localhost:1234", "ftp://example.com", "https://", "https://example.com:114344/v1"],
)
async def test_an_address_that_cannot_work_is_refused(client, provider, typed):
    error = await refusal(client.post("/api/connections", json={"base_url": typed}))
    assert error["kind"] == "invalid" and "https://" in error["message"]
    assert provider.asked == []


@one_database
async def test_a_password_in_an_address_would_be_stored_readable_so_it_is_refused(client, provider):
    error = await refusal(client.post("/api/connections", json={"base_url": "https://me:hunter2@example.com/v1"}))
    assert error["kind"] == "invalid" and "password" in error["message"] and "hunter2" not in str(error)
    assert provider.asked == []


async def test_an_address_without_a_list_is_tried_once_more_with_the_version(add, provider):
    provider.at["http://127.0.0.1:1234"] = NO_PAGE
    added = await add(preset="custom", base_url="http://127.0.0.1:1234")
    assert added["base_url"] == "http://127.0.0.1:1234/v1"
    assert [asked.base_url for asked in provider.asked] == ["http://127.0.0.1:1234", "http://127.0.0.1:1234/v1"]


@one_database
async def test_the_resource_address_of_azure_is_completed(add, provider):
    provider.at["https://mine.openai.azure.com"] = NO_PAGE
    added = await add(preset="azure", base_url="https://mine.openai.azure.com/")
    assert added["base_url"] == "https://mine.openai.azure.com/openai/v1"


@one_database
async def test_when_the_version_does_not_help_the_first_answer_counts(client, provider):
    provider.answer = NO_PAGE
    error = await refusal(client.post("/api/connections", json={"base_url": "https://example.com/api"}))
    assert error["kind"] == "unknown_model" and error["detail"] == "Not Found"
    assert error["message"] == "There is no list of models at https://example.com/api. Check the address."
    assert len(provider.asked) == 2


@one_database
async def test_when_the_version_leads_to_a_closed_door_the_person_hears_about_the_key(client, provider):
    provider.answer = NO_PAGE
    provider.at["https://example.com/v1"] = REFUSED
    error = await refusal(client.post("/api/connections", json={"base_url": "https://example.com"}))
    assert error["kind"] == "bad_key"


@one_database
@pytest.mark.parametrize(
    ("base_url", "answer"),
    [("https://example.com", REFUSED), ("https://example.com/v1", NO_PAGE)],
    ids=["a wrong key", "an address that has the version"],
)
async def test_a_second_try_is_only_made_where_it_can_help(client, provider, base_url, answer):
    provider.answer = answer
    await refusal(client.post("/api/connections", json={"base_url": base_url}))
    assert len(provider.asked) == 1


@one_database
async def test_an_address_of_ones_own_is_named_after_its_host(add):
    assert (await add(preset="custom", base_url="https://models.example.com/v1"))["name"] == "models.example.com"
    assert (await add(preset="custom", base_url="https://models.example.com/v1", name=" Work "))["name"] == "Work"


@one_database
async def test_two_servers_on_this_computer_are_told_apart_by_their_ports(add):
    addresses = "http://127.0.0.1:8000/v1", "http://localhost:8001/v1", "http://[::1]:8002/v1"
    names = [(await add(preset="custom", base_url=address))["name"] for address in addresses]
    assert names == ["127.0.0.1:8000", "localhost:8001", "[::1]:8002"]


@one_database
async def test_a_refusal_speaks_to_somebody_who_has_the_form_open(client, provider):
    provider.answer = ProviderError("bad_key", "OpenAI did not accept the key. Check it in Settings.", "401")
    error = await refusal(client.post("/api/connections", json={"preset": "openai", "key": KEY}))
    assert (error["message"], error["detail"]) == ("OpenAI did not accept the key. Check it.", "401")


@one_database
async def test_a_connection_that_stopped_working_still_says_where_to_look(client, add, provider):
    added = await add()
    provider.answer = ProviderError("bad_key", "OpenAI did not accept the key. Check it in Settings.")
    refreshed = (await client.post(f"/api/connections/{added['id']}/refresh")).json()
    assert refreshed["last_error"]["message"] == "OpenAI did not accept the key. Check it in Settings."


async def test_values_that_no_database_can_hold_are_refused(client, add, provider):
    path = f"/api/connections/{(await add())['id']}"
    for fields in ({"position": 10**20}, {"key_env": "X" * 101}, {"key": "k" * 5_000}, {"name": "n" * 101}):
        assert (await refusal(client.patch(path, json=fields)))["kind"] == "invalid"
    long, many = "https://example.com/" + "\u00e4" * 400, {"extra_models": ["a-long-name"] * 10_000}
    for fields in ({"base_url": long}, {"options": many}):
        assert (await refusal(client.patch(path, json=fields)))["kind"] == "invalid"
    assert len(provider.asked) == 1


async def test_characters_that_no_database_can_hold_are_left_out(client, add, provider):
    path = f"/api/connections/{(await add())['id']}"
    sent = (
        r'{"name": "W\u0000ork", "key": "\ud800123456789abc", "options": {"extra_models": ["o\u00003"], "size": NaN}}'
    )
    changed = await client.patch(path, content=sent, headers={"Content-Type": "application/json"})
    assert changed.status_code == 200
    connection = changed.json()
    assert (connection["name"], ids(connection)[0], connection["options"]["size"]) == ("Work", "o3", None)
    assert provider.asked[-1].key == "?123456789abc"
    provider.answer = ProviderError("bad_response", "This is no server for models.", "GIF89a\0\0")
    refreshed = (await client.post(f"{path}/refresh")).json()
    assert refreshed["last_error"]["detail"] == "GIF89a"


@one_database
@pytest.mark.parametrize(
    "headers",
    [
        {"X-Team": "caf\u00e9"},
        {"X-Team": "blue\r\nX-Admin: yes"},
        {"X Team": "blue"},
        {"X-Team:": "blue"},
        {"": "blue"},
    ],
    ids=ascii,
)
async def test_headers_that_cannot_be_sent_are_never_stored(client, add, provider, headers):
    path = f"/api/connections/{(await add())['id']}"
    for save_anyway in (False, True):
        error = await refusal(client.patch(path, json={"headers": headers, "save_anyway": save_anyway}))
        assert error["kind"] == "invalid" and "header" in error["message"].lower()
    assert len(provider.asked) == 1


@one_database
async def test_spaces_around_headers_are_taken_away(add, provider):
    await add(headers={" X-Team ": " blue, green\n", "X-Empty": ""})
    assert provider.asked[0].headers == {"X-Team": "blue, green", "X-Empty": ""}


@one_database
async def test_an_unknown_provider_and_a_wrong_protocol_are_refused(client, provider):
    assert (await refusal(client.post("/api/connections", json={"preset": "nobody"})))["kind"] == "invalid"
    body = {"preset": "openai", "key": KEY, "protocol": "telnet"}
    assert (await refusal(client.post("/api/connections", json=body)))["kind"] == "invalid"
    assert provider.asked == []


async def test_a_second_key_for_the_same_provider_can_be_told_from_the_first(add):
    names = [(await add())["name"] for _ in range(3)]
    assert names == ["OpenAI", "OpenAI 2", "OpenAI 3"]
    assert (await add(name="OpenAI"))["name"] == "OpenAI"  # somebody who types a name means it
    long = f"https://{'a' * 60}.{'b' * 60}.example/v1"
    names = [(await add(preset="custom", base_url=long))["name"] for _ in range(2)]
    assert (len(names[0]), names[1]) == (100, f"{names[0][:90]} 2")


async def test_new_connections_go_to_the_end(client, add):
    for name in ("first", "second", "third"):
        await add(name=name)
    assert [connection["name"] for connection in await listed(client)] == ["first", "second", "third"]


# ---- ids typed by hand ----


async def test_ids_typed_by_hand_are_always_in_the_list_and_come_first(client, add, provider):
    typed = [" my-deployment ", "gpt-6-luna", "my-deployment", ""]
    added = await add(options={"extra_models": typed, "other": 1})
    assert added["options"] == {"extra_models": ["my-deployment", "gpt-6-luna"], "other": 1}
    assert sorted(ids(added)) == ["gpt-6-luna", "gpt-6.2-sol", "my-deployment", "text-embedding-3-small"]
    assert set(ids(added)[:2]) == {"gpt-6-luna", "my-deployment"}
    provider.answer = [ModelInfo(id="gpt-6.2-sol")]
    refreshed = (await client.post(f"/api/connections/{added['id']}/refresh")).json()
    assert sorted(ids(refreshed)) == ["gpt-6-luna", "gpt-6.2-sol", "my-deployment"]


async def test_typing_an_id_asks_nobody_and_taking_it_back_removes_it(client, add, provider):
    added = await add()
    path = f"/api/connections/{added['id']}"
    changed = (await client.patch(path, json={"options": {"extra_models": ["o3", "gpt-6-luna"]}})).json()
    assert len(ids(changed)) == 4 and changed["models"][-1]["kind"] == "embedding"
    assert next(model for model in changed["models"] if model["id"] == "o3")["name"] == "o3"
    changed = (await client.patch(path, json={"options": {}})).json()
    assert sorted(ids(changed)) == sorted(ids(added))
    assert len(provider.asked) == 1


async def test_a_typed_model_can_be_chosen_even_where_it_seems_to_be_for_something_else(client, add, provider):
    provider.answer = [ModelInfo(id="gpt-audio"), ModelInfo(id="gpt-realtime-2")]
    added = await add(options={"extra_models": ["gpt-audio", "gpt-5-search-api"]})
    assert [(model["id"], model["kind"]) for model in added["models"]] == [
        ("gpt-audio", "chat"),
        ("gpt-5-search-api", "chat"),
        ("gpt-realtime-2", "other"),
    ]


@one_database
async def test_a_typed_model_whose_name_says_what_it_is_for_is_not_offered_for_chats(add, provider):
    """A server at home seldom lists its whisper, so people type the name."""
    provider.answer = [ModelInfo(id="llama-3.3-70b")]
    typed = ["whisper-small", "flux-dev", "my-own-model"]
    added = await add(preset="custom", base_url="http://127.0.0.1:8000/v1", options={"extra_models": typed})
    assert {model["id"]: model["kind"] for model in added["models"]} == {
        "whisper-small": "transcription",
        "flux-dev": "image",
        "my-own-model": "chat",
        "llama-3.3-70b": "chat",
    }


@one_database
@pytest.mark.parametrize("typed", ["o3", {"o3": 1}, [1], [["o3"]]])
async def test_typed_ids_have_to_be_a_list_of_texts(client, provider, typed):
    body = {"preset": "openai", "key": KEY, "options": {"extra_models": typed}}
    assert (await refusal(client.post("/api/connections", json=body)))["kind"] == "invalid"
    assert provider.asked == []


# ---- pictures and dictation ----

PICTURES = [ModelInfo(id="gpt-image-2"), ModelInfo(id="gpt-image-2.6-flare"), ModelInfo(id="gpt-6.2-sol")]
WHISPER = ModelInfo(id="whisper-1", kind="transcription")


async def stored(client) -> dict:
    return (await client.get("/api/me")).json()["settings"]


async def chosen(client) -> dict:
    settings = await stored(client)
    return {name: settings[name] and settings[name]["model_id"] for name in ("image_model", "transcription_model")}


async def test_the_first_provider_that_can_make_pictures_or_listen_is_used_for_it(client, add, provider):
    assert await chosen(client) == {"image_model": None, "transcription_model": None}
    await add()
    assert await chosen(client) == {"image_model": None, "transcription_model": None}, "it only chats"
    provider.answer = [*PICTURES, WHISPER, ModelInfo(id="gpt-transcribe")]
    added = await add(name="second")
    assert await chosen(client) == {"image_model": "gpt-image-2.6-flare", "transcription_model": "gpt-transcribe"}
    assert (await stored(client))["image_model"]["connection_id"] == added["id"]


async def test_a_provider_without_the_suggested_model_is_used_with_another_one(client, add, provider):
    provider.answer = [ModelInfo(id="flux-dev", kind="image"), ModelInfo(id="gemma4", transcribes=True)]
    await add(preset="custom", base_url="http://127.0.0.1:8000/v1")
    assert await chosen(client) == {"image_model": "flux-dev", "transcription_model": "gemma4"}


async def test_who_switched_pictures_off_is_left_alone_by_the_next_provider(client, add, provider):
    provider.answer = PICTURES
    added = await add()
    await client.patch("/api/settings", json={"image_model": None})
    await add(name="second")
    await client.post(f"/api/connections/{added['id']}/refresh")
    await client.patch(f"/api/connections/{added['id']}", json={"key": OTHER_KEY})
    assert (await chosen(client))["image_model"] is None


async def test_a_model_that_was_chosen_by_hand_is_not_replaced(client, add, provider):
    """Its own provider may not say that it makes pictures, or not say so today."""
    added = await add(preset="custom", base_url="http://127.0.0.1:8000/v1")
    mine = {"connection_id": added["id"], "model_id": "my-painter"}
    await client.patch("/api/settings", json={"image_model": mine})
    provider.answer = [*PICTURES, WHISPER]
    await add(name="second")
    assert (await stored(client))["image_model"] == mine
    assert (await chosen(client))["transcription_model"] == "whisper-1"


@one_database
async def test_a_provider_that_learns_to_make_pictures_is_used_for_them(client, add, provider):
    added = await add()
    provider.answer = PICTURES
    await client.post(f"/api/connections/{added['id']}/refresh")
    assert (await chosen(client))["image_model"] == "gpt-image-2.6-flare"


@one_database
async def test_a_typed_model_for_recordings_is_used_for_dictation(client, add):
    added = await add()
    await client.patch(f"/api/connections/{added['id']}", json={"options": {"extra_models": ["whisper-small"]}})
    assert (await chosen(client))["transcription_model"] == "whisper-small"


async def test_what_a_provider_was_chosen_for_goes_with_it(client, add, provider):
    provider.answer = [*PICTURES, WHISPER]
    first, second = await add(), await add(name="second")
    helper = {"connection_id": second["id"], "model_id": "gpt-6.2-sol"}
    await client.patch("/api/settings", json={"helper_model": helper, "about": "A baker"})
    await client.delete(f"/api/connections/{first['id']}")
    left = await stored(client)
    assert await chosen(client) == {"image_model": None, "transcription_model": None}
    assert (left["helper_model"], left["about"]) == (helper, "A baker")


# ---- changing ----


async def test_only_the_sent_fields_change_and_nobody_is_asked(client, add, provider):
    added = await add()
    path = f"/api/connections/{added['id']}"
    changed = (await client.patch(path, json={"name": " Work ", "enabled": False, "position": 7})).json()
    assert changed == added | {"name": "Work", "enabled": False}
    unchanged = {"name": None, "base_url": added["base_url"], "protocol": added["protocol"], "key_env": None}
    assert (await client.patch(path, json=unchanged)).json() == changed
    assert len(provider.asked) == 1


async def test_the_order_can_be_changed(client, add):
    first, second = await add(name="first"), await add(name="second")
    await client.patch(f"/api/connections/{first['id']}", json={"position": 1})
    await client.patch(f"/api/connections/{second['id']}", json={"position": 0})
    assert [connection["name"] for connection in await listed(client)] == ["second", "first"]


async def test_a_new_key_is_tried_out_before_it_replaces_the_old_one(client, add, provider):
    path = f"/api/connections/{(await add())['id']}"
    provider.answer = REFUSED
    assert (await refusal(client.patch(path, json={"key": OTHER_KEY})))["kind"] == "bad_key"
    assert (await listed(client))[0]["key_hint"] == "wxyz"
    provider.answer = [ModelInfo(id="gpt-6-luna")]
    changed = (await client.patch(path, json={"key": f" {OTHER_KEY}\n"})).json()
    assert changed["key_hint"] == "9876" and ids(changed) == ["gpt-6-luna"]
    await client.post(f"{path}/refresh")
    assert [asked.key for asked in provider.asked] == [KEY, OTHER_KEY, OTHER_KEY, OTHER_KEY]


async def test_a_new_key_that_is_saved_anyway_keeps_the_list(client, add, provider):
    added = await add()
    provider.answer = REFUSED
    path = f"/api/connections/{added['id']}"
    changed = (await client.patch(path, json={"key": OTHER_KEY, "save_anyway": True})).json()
    assert changed["last_error"]["kind"] == "bad_key"
    assert ids(changed) == ids(added) and changed["models_at"] == added["models_at"]


async def test_a_stored_key_never_goes_to_another_server(client, add, provider):
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    for address in ("https://example.org/v1", "http://example.com/v1", "https://example.com:8443/v1"):
        for more in ({}, {"key_env": None}, {"save_anyway": True}):
            error = await refusal(client.patch(path, json={"base_url": address} | more))
            assert error["kind"] == "key_needed" and "key" in error["message"]
    assert len(provider.asked) == 1
    changed = (await client.patch(path, json={"base_url": "https://example.org/v1", "key": OTHER_KEY})).json()
    assert changed["base_url"] == "https://example.org/v1"
    assert (provider.asked[1].base_url, provider.asked[1].key) == ("https://example.org/v1", OTHER_KEY)


async def test_a_key_from_the_environment_does_not_follow_to_another_server_either(client, add, provider, monkeypatch):
    monkeypatch.setenv("WORK_API_KEY", KEY)
    fields = {"preset": "custom", "base_url": "https://example.com/v1", "key": None, "key_env": "WORK_API_KEY"}
    path = f"/api/connections/{(await add(**fields))['id']}"
    moved = {"base_url": "https://example.org/v1"}
    assert (await refusal(client.patch(path, json=moved)))["kind"] == "key_needed"
    assert (await client.patch(path, json=moved | {"key_env": "WORK_API_KEY"})).status_code == 200


async def test_stored_headers_do_not_follow_to_another_server(client, add, provider):
    fields = {"preset": "custom", "base_url": "https://example.com/v1", "headers": {"X-Auth": "secret"}}
    path = f"/api/connections/{(await add(**fields))['id']}"
    moved = {"base_url": "https://example.org/v1", "key": OTHER_KEY}
    error = await refusal(client.patch(path, json=moved))
    assert error["kind"] == "key_needed" and "headers" in error["message"]
    assert (await client.patch(path, json=moved | {"headers": {}})).status_code == 200
    assert provider.asked[-1].headers == {}


async def test_another_path_on_the_same_server_keeps_the_key(client, add, provider):
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    assert (await client.patch(path, json={"base_url": "https://EXAMPLE.com:443/v2/"})).status_code == 200
    assert (provider.asked[1].base_url, provider.asked[1].key) == ("https://example.com/v2", KEY)


async def test_a_connection_without_secrets_can_move_freely(client, add, provider):
    path = f"/api/connections/{(await add(preset='ollama', key=None))['id']}"
    changed = (await client.patch(path, json={"base_url": "http://192.168.1.9:11434"})).json()
    assert changed["base_url"] == "http://192.168.1.9:11434"


async def test_the_list_of_the_old_server_does_not_stay(client, add, provider):
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    provider.answer = REFUSED
    moved = {"base_url": "https://example.org/v1", "key": OTHER_KEY, "save_anyway": True}
    changed = (await client.patch(path, json=moved)).json()
    assert changed["models"] == [] and "models_at" not in changed


async def test_a_key_can_be_taken_away_or_come_from_somewhere_else(client, add, provider, monkeypatch):
    monkeypatch.setenv("WORK_API_KEY", OTHER_KEY)
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    changed = (await client.patch(path, json={"key_env": "WORK_API_KEY"})).json()
    assert (changed["key_env"], changed["key_hint"]) == ("WORK_API_KEY", "")
    changed = (await client.patch(path, json={"key": KEY})).json()
    assert "key_env" not in changed and changed["key_hint"] == "wxyz"
    changed = (await client.patch(path, json={"key": None})).json()
    assert (changed["has_key"], changed["key_hint"]) == (False, "")
    assert [asked.key for asked in provider.asked] == [KEY, OTHER_KEY, KEY, ""]


async def test_what_a_model_refused_is_forgotten_with_the_server_that_refused_it(client, add, runtime):
    added = await add(preset="custom", base_url="https://example.com/v1")
    path = f"/api/connections/{added['id']}"

    async def quirks():
        async with runtime.db.read() as session:
            return await session.scalar(select(Connection.quirks))

    await connections.remember_quirk(runtime.db, added["id"], "small", "temperature")
    await client.patch(path, json={"name": "Renamed"})
    assert await quirks() == {"small": ["temperature"]}
    await client.patch(path, json={"base_url": "https://example.com/v2"})
    assert await quirks() == {}


async def test_a_key_that_can_no_longer_be_read_is_repaired_by_entering_it_again(client, add, runtime, monkeypatch):
    added = await add()
    path = f"/api/connections/{added['id']}"
    monkeypatch.setattr(config.settings, "podium_secret_key", "another install")
    appkey.forget_cached_key()
    monkeypatch.setattr("app.api.deps.identify", lambda _token: _local())
    refreshed = (await client.post(f"{path}/refresh")).json()
    assert refreshed["last_error"]["kind"] == "key_unreadable" and ids(refreshed) == ids(added)
    assert (await client.patch(path, json={"name": "Renamed"})).status_code == 200
    changed = (await client.patch(path, json={"key": OTHER_KEY})).json()
    assert changed["key_hint"] == "9876" and "last_error" not in changed


async def test_headers_that_can_no_longer_be_read_are_asked_for_by_name(client, add, monkeypatch):
    path = f"/api/connections/{(await add(headers={'X-Team': 'blue'}))['id']}"
    monkeypatch.setattr(config.settings, "podium_secret_key", "another install")
    appkey.forget_cached_key()
    monkeypatch.setattr("app.api.deps.identify", lambda _token: _local())
    assert (await listed(client))[0]["header_names"] == []
    error = await refusal(client.patch(path, json={"key": OTHER_KEY}))
    assert error["message"] == "The headers for OpenAI can no longer be read. Enter them again."
    assert (await client.patch(path, json={"key": OTHER_KEY, "headers": {"X-Team": "red"}})).status_code == 200


async def _local():
    return Identity("local")


# ---- asking again ----


async def test_models_that_disappeared_disappear_and_new_ones_come(client, add, provider):
    added = await add()
    provider.answer = [ModelInfo(id="gpt-6.2-sol"), ModelInfo(id="brand-new", released="2027-01-01")]
    refreshed = (await client.post(f"/api/connections/{added['id']}/refresh")).json()
    assert ids(refreshed) == ["gpt-6.2-sol", "brand-new"]
    assert refreshed["models_at"] > added["models_at"]


async def test_a_failed_refresh_keeps_the_list_and_says_why(client, add, provider):
    added = await add()
    provider.answer = ProviderError("not_running", "Nothing answers.", "refused")
    refreshed = (await client.post(f"/api/connections/{added['id']}/refresh")).json()
    error = {"kind": "not_running", "message": "Nothing answers.", "detail": "refused"}
    assert refreshed == added | {"last_error": error}
    assert await listed(client) == [refreshed]
    provider.answer = [ModelInfo(id="gpt-6.2-sol")]
    assert "last_error" not in (await client.post(f"/api/connections/{added['id']}/refresh")).json()


async def test_asking_again_forgets_what_a_model_refused_once(client, add, provider, runtime):
    """The provider may take it by now, or it was only a server that was set up wrongly for an hour."""
    added = await add()
    await connections.remember_quirk(runtime.db, added["id"], "gpt-6-luna", "tools")

    async def quirks():
        async with runtime.db.read() as session:
            return await session.scalar(select(Connection.quirks))

    provider.answer = ProviderError("not_running", "Nothing answers.", "refused")
    await client.post(f"/api/connections/{added['id']}/refresh")
    assert await quirks() == {"gpt-6-luna": ["tools"]}
    provider.answer = [ModelInfo(id="gpt-6-luna")]
    await client.post(f"/api/connections/{added['id']}/refresh")
    assert await quirks() == {}


async def test_an_endless_list_is_cut_before_it_is_kept(client, add, provider):
    provider.answer = [ModelInfo(id=f"model-{number}") for number in range(MOST_MODELS + 5)]
    assert len(ids(await add(preset="custom", base_url="https://example.com/v1"))) == MOST_MODELS


@pytest.fixture
def overtaken(client, provider):
    """Sends a request, moves the connection to another server while the first one still waits, then lets it go on."""

    async def overtaken(path, first):
        provider.wait = asyncio.Event()
        request = asyncio.create_task(first)
        async with asyncio.timeout(5):
            while len(provider.asked) < 2:
                await asyncio.sleep(0.001)
        waiting, provider.wait = provider.wait, None
        provider.at["https://example.org/v1"] = [ModelInfo(id="new-server")]
        moved = await client.patch(path, json={"base_url": "https://example.org/v1", "key": OTHER_KEY})
        assert moved.status_code == 200
        waiting.set()
        return await request

    return overtaken


async def test_a_refresh_does_not_undo_what_changed_while_it_waited(client, add, provider, overtaken):
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    provider.at["https://example.com/v1"] = REFUSED
    refreshed = (await overtaken(path, client.post(f"{path}/refresh"))).json()
    assert ids(refreshed) == ["new-server"] and "last_error" not in refreshed


async def test_a_key_for_the_old_server_does_not_arrive_at_the_new_one_late(client, add, provider, overtaken):
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    late = await overtaken(path, client.patch(path, json={"key": "for-the-old-server-only"}))
    assert (late.status_code, late.json()["error"]["kind"]) == (409, "changed_meanwhile")
    [connection] = await listed(client)
    assert (connection["base_url"], connection["key_hint"]) == ("https://example.org/v1", "9876")


async def test_two_changes_at_the_same_moment_both_count(add, runtime):
    added = await add()
    connection_id = uuid.UUID(added["id"])
    await connections.remember_quirk(runtime.db, added["id"], "small", "temperature")
    async with runtime.db.write() as session:
        row = await connections.get_connection(session, "local", connection_id, to_change=True)
        row.quirks = row.quirks | {"small": ["temperature", "top_p"]}
        second = asyncio.create_task(connections.remember_quirk(runtime.db, added["id"], "small", "tools"))
        await asyncio.sleep(0.1)  # long enough to read what is about to change
    await second
    async with runtime.db.read() as session:
        assert await session.scalar(select(Connection.quirks)) == {"small": ["temperature", "top_p", "tools"]}


async def test_a_change_waits_for_another_one_that_is_being_saved(client, add, provider, runtime):
    """Else the key that was tried out at the old server is stored beside the address of the new one."""
    path = f"/api/connections/{(await add(preset='custom', base_url='https://example.com/v1'))['id']}"
    async with runtime.db.write() as session:
        row = await connections.get_connection(session, "local", uuid.UUID(path.rpartition("/")[2]), to_change=True)
        row.base_url = "https://example.org/v1"
        late = asyncio.create_task(client.patch(path, json={"key": "for-the-old-server-only"}))
        while len(provider.asked) < 2:  # the old server is asked about the key first
            await asyncio.sleep(0.001)
        await asyncio.sleep(0.05)  # long enough to come to the lock
    assert (await late).status_code == 409


# ---- removing, loading, looking around ----


async def test_a_removed_connection_is_gone_and_the_others_stay(client, add):
    first, second = await add(name="first"), await add(name="second")
    assert (await client.delete(f"/api/connections/{first['id']}")).status_code == 204
    assert [connection["id"] for connection in await listed(client)] == [second["id"]]
    assert (await client.delete(f"/api/connections/{first['id']}")).status_code == 404


async def test_someone_elses_connection_looks_like_none(client, runtime, provider):
    await ensure_user(runtime.db, Identity("someone-else"))
    theirs = await connections.create(runtime, Identity("someone-else"), {"preset": "openai", "key": KEY})
    path = f"/api/connections/{theirs.id}"
    for request in (
        client.patch(path, json={"name": "Mine now"}),
        client.delete(path),
        client.post(f"{path}/refresh"),
        client.post(f"{path}/load", json={"model_id": "small"}),
    ):
        error = await refusal(request, 404)
        assert error["message"] == "This connection does not exist, or it was deleted."
    assert await listed(client) == []
    assert len(provider.asked) == 1


@one_database
async def test_only_ollama_is_told_to_load_a_model(client, add, monkeypatch):
    loaded = []

    async def load(_http, target, model_id):
        loaded.append((target.base_url, model_id))
        if model_id == "gone":
            raise ProviderError("unknown_model", "Ollama does not have this model.")

    monkeypatch.setattr(providers, "ollama", SimpleNamespace(load=load), raising=False)
    ollama, openai = await add(preset="ollama", key=None), await add()
    for connection in (ollama, openai):
        answer = await client.post(f"/api/connections/{connection['id']}/load", json={"model_id": "small"})
        assert answer.status_code == 204
    assert loaded == [("http://127.0.0.1:11434", "small")]
    error = await refusal(client.post(f"/api/connections/{ollama['id']}/load", json={"model_id": "gone"}))
    assert error["kind"] == "unknown_model"


@one_database
async def test_what_this_computer_offers_is_shown_until_it_is_connected(client, add, monkeypatch):
    monkeypatch.setattr(discovery, "PORTS", ())
    monkeypatch.setenv("OLLAMA_HOST", "https://not.on.this.computer.example.com")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    detected = await client.get("/api/connections/detect")
    assert detected.json() == [
        {
            "preset": "openai",
            "name": "OpenAI",
            "base_url": "https://api.openai.com/v1",
            "key_env": "OPENAI_API_KEY",
            "models": None,
        }
    ]
    await add(key=None, key_env="OPENAI_API_KEY")
    assert (await client.get("/api/connections/detect")).json() == []


# ---- hosted ----


@pytest.fixture
async def member(runtime, monkeypatch):
    """Somebody with an account on hosted Podium."""
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    monkeypatch.setattr(config.settings, "guest_jwt_secret", "s" * 32)
    me = Identity("user_1")
    await ensure_user(runtime.db, me)
    return me


@one_database
@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"base_url": "http://example.com/v1"}, id="no encryption"),
        pytest.param({"base_url": "https://127.0.0.1/v1"}, id="the server itself"),
        pytest.param({"base_url": "https://10.0.0.5/v1"}, id="the network of the server"),
        pytest.param({"base_url": "https://database.internal/v1"}, id="a name in the network of the server"),
        pytest.param({"preset": "ollama"}, id="a local runtime"),
        pytest.param({"preset": "ollama", "base_url": "https://example.com"}, id="a local runtime somewhere else"),
        pytest.param({"preset": "openai", "key_env": "CLERK_SECRET_KEY"}, id="the environment of the server"),
    ],
)
async def test_hosted_podium_keeps_people_away_from_its_own_server(runtime, member, provider, monkeypatch, fields):
    monkeypatch.setenv("CLERK_SECRET_KEY", "the server's own")
    for save_anyway in (False, True):
        with pytest.raises(Problem) as refused:
            await connections.create(runtime, member, fields, save_anyway=save_anyway)
        assert (refused.value.status, refused.value.kind) == (422, "invalid")
        assert refused.value.message.startswith("Hosted Podium")
    assert provider.asked == []


@one_database
@pytest.mark.parametrize(
    "fields",
    [{"base_url": "http://example.com/v1"}, {"base_url": "https://[::1]/v1"}, {"key_env": "CLERK_SECRET_KEY"}],
    ids=str,
)
async def test_a_connection_on_hosted_podium_cannot_be_turned_against_it_later(runtime, member, provider, fields):
    mine = await connections.create(runtime, member, {"base_url": "https://example.com/v1"})
    for save_anyway in (False, True):
        with pytest.raises(Problem, match="Hosted Podium"):
            await connections.change(runtime, member, mine.id, fields, save_anyway)
    assert len(provider.asked) == 1


@one_database
async def test_hosted_podium_offers_no_preset_that_needs_a_computer_of_ones_own(visitor, runtime, member):
    token, _ = await new_guest(runtime.db)
    visitor.headers["Authorization"] = f"Bearer {token}"
    offered = [preset["id"] for preset in (await visitor.get("/api/presets")).json()]
    assert "openai" in offered and "custom" in offered
    assert not {"ollama", "lmstudio", "llamacpp", "vllm", "litellm"} & set(offered)


async def test_guests_cannot_add_connections(visitor, runtime, member, provider):
    token, _ = await new_guest(runtime.db)
    visitor.headers["Authorization"] = f"Bearer {token}"
    error = await refusal(visitor.post("/api/connections", json={"preset": "openai", "key": KEY}), 403)
    assert error["kind"] == "guests_cannot" and "Sign in" in error["message"]
    assert provider.asked == []
    assert (await visitor.get("/api/connections")).json() == []


# ---- everything a chat needs ----


async def test_a_chat_can_use_a_model_that_is_in_no_list(add, runtime):
    added = await add()

    async def resolve(model_id):
        async with runtime.db.read() as session:
            ref = ModelRef(connection_id=added["id"], model_id=model_id)
            return await connections.resolve(session, Identity("local"), ref)

    target, model = await resolve("gpt-6.2-sol")
    assert target.key == KEY and model.context == 1_050_000
    assert (await resolve("gpt-6-sol"))[1].context, "the catalog knows it"
    assert (await resolve("never-heard-of"))[1] == ModelInfo(id="never-heard-of", name="never-heard-of")


async def test_a_connection_that_is_switched_off_is_not_used(client, add, runtime):
    added = await add()
    await client.patch(f"/api/connections/{added['id']}", json={"enabled": False})
    async with runtime.db.read() as session:
        with pytest.raises(Problem, match="OpenAI is switched off") as refused:
            ref = ModelRef(connection_id=added["id"], model_id="gpt-6.2-sol")
            await connections.resolve(session, Identity("local"), ref)
    assert refused.value.status == 409


async def test_everything_else_goes_on_while_a_key_is_opened(add, runtime, monkeypatch):
    """Hosted, another server opens the key, and that can take a while."""
    added = await add()
    begun, others_went_on = threading.Event(), threading.Event()

    def slowly(_cipher):
        begun.set()
        assert others_went_on.wait(5)
        return KEY

    monkeypatch.setattr(connections, "decrypt", slowly)
    async with runtime.db.read() as session:
        ref = ModelRef(connection_id=added["id"], model_id="gpt-6.2-sol")
        resolving = asyncio.create_task(connections.resolve(session, Identity("local"), ref))
        while not begun.is_set():
            await asyncio.sleep(0.001)
        others_went_on.set()
        assert (await resolving)[0].key == KEY


async def test_connections_from_an_older_podium_offer_the_models_of_the_catalog(client, runtime):
    async with runtime.db.write() as session:
        address = {"protocol": "openai-responses", "base_url": "https://api.openai.com/v1"}
        session.add(Connection(user_id="local", name="OpenAI", preset="openai", models=[], **address))
    [connection] = await listed(client)
    assert ids(connection)[0] == "gpt-6.2-sol" and "models_at" not in connection


# ---- the whole way, with the real adapters ----

CLAUDE = {"type": "model", "id": "claude-opus-5-6", "display_name": "Claude Opus 5.6"}
GEMINI = {"name": "models/gemini-helium", "displayName": "Helium", "supportedGenerationMethods": ["generateContent"]}


@one_database
@pytest.mark.parametrize(
    ("preset", "path", "answer", "header", "expected"),
    [
        ("anthropic", "/v1/models", {"data": [CLAUDE], "has_more": False}, "x-api-key", "Claude Opus 5.6"),
        ("google", "/v1beta/models", {"models": [GEMINI]}, "x-goog-api-key", "Helium"),
    ],
)
async def test_a_real_server_is_asked_and_the_catalog_adds_the_rest(
    client, monkeypatch, preset, path, answer, header, expected
):
    monkeypatch.setattr(connections, "adapter_for", adapter_for)
    async with ModelServer() as server:
        server.on(path, reply(answer))
        body = {"preset": preset, "base_url": server.url, "key": KEY}
        added = (await client.post("/api/connections", json=body)).json()
        assert KEY in server.request.headers[header]
    [model] = added["models"]
    assert (model["id"], model["name"]) == (PRESETS[preset].first_model, expected)
    assert model["context"] >= 1_000_000 and model["price"] and model["reasoning"]["efforts"]


async def test_numbers_that_are_none_do_not_make_the_connections_unreadable(client, monkeypatch):
    monkeypatch.setattr(connections, "adapter_for", adapter_for)
    odd = b'{"data": [{"id": "m", "context_length": 1e999, "pricing": {"prompt": "1e999", "completion": "1"}}]}'
    async with ModelServer() as server:
        server.on("/v1/models", reply(odd))
        added = await client.post("/api/connections", json={"base_url": f"{server.url}/v1"})
    assert added.status_code == 201, added.text
    assert [ids(connection) for connection in await listed(client)] == [["m"]]


async def test_a_list_nobody_can_read_does_not_replace_the_last_good_one(client, monkeypatch):
    monkeypatch.setattr(connections, "adapter_for", adapter_for)
    async with ModelServer() as server:
        server.on("/v1/models", reply({"data": [{"id": "m"}]}))
        added = (await client.post("/api/connections", json={"base_url": f"{server.url}/v1"})).json()
        server.on("/v1/models", reply({"data": [{"model": "m"}, {"model": "n"}]}))
        refreshed = (await client.post(f"/api/connections/{added['id']}/refresh")).json()
    assert ids(refreshed) == ["m"] and refreshed["last_error"]["kind"] == "bad_response"


# ---- speed ----


async def test_five_hundred_models_stay_small_and_quick(client, add, provider):
    provider.answer = [
        ModelInfo(
            id=f"some-company/some-model-{number}",
            name=f"Some Company: Some Model {number}",
            context=131_072,
            max_output=32_768,
            images=True,
            pdfs=False,
            tools=True,
            reasoning=Reasoning(efforts=["low", "medium", "high"], can_turn_off=True),
            price=Price(input=0.25, output=1.25, cached=0.025),
            released="2026-11-17",
        )
        for number in range(500)
    ]
    await add(preset="openrouter", key="sk-or-0123456789")
    took = []
    for _ in range(3):  # the machine can be busy with something else
        started = time.perf_counter()
        answer = await client.get("/api/connections")
        took.append(time.perf_counter() - started)
    assert min(took) < 0.5
    assert len(answer.json()[0]["models"]) == 500
    assert len(answer.content) < 200_000
    assert b"null" not in answer.content
