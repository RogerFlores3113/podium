"""What this computer has to offer: keys in the environment and runtimes that answer.

The answers of the runtimes are shortened copies of what their servers send.
"""

import time

import httpx2
import pytest

from app import config
from app.providers import discovery
from app.providers.discovery import Found, detect
from app.providers.presets import PRESETS
from tests.providers.wire import NOTHING, ModelServer, reply

UNKNOWN_TO_LM_STUDIO = {"error": "Unexpected endpoint or method. (GET /api/tags)"}
OLLAMA = {
    "/api/tags": {
        "models": [{"name": "qwen3.8:27b", "model": "qwen3.8:27b", "size": 17, "digest": "ab", "details": {}}]
    },
    "/v1/models": {"object": "list", "data": [{"id": "qwen3.8:27b", "object": "model", "owned_by": "library"}]},
}
OLLAMA_0_40 = {  # the first one that says here what a model can do
    "/api/tags": {
        "models": [
            {"name": "embeddinggemma:latest", "details": {"family": "gemma3"}, "capabilities": ["embedding"]},
            {
                "name": "qwen3.8:27b",
                "details": {"family": "qwen3"},
                "capabilities": ["completion", "tools", "thinking"],
            },
        ]
    },
}
EMPTY_OLLAMA = {"/api/tags": {"models": []}, "/v1/models": {"object": "list", "data": None}}
LM_STUDIO = {
    "/api/v1/models": {
        "models": [
            {"type": "llm", "key": "qwen/qwen3.8-27b", "display_name": "Qwen3.8 27B", "loaded_instances": []},
            {"type": "embedding", "key": "text-embedding-nomic-embed-text-v1.5", "loaded_instances": []},
        ]
    },
    "/api/tags": UNKNOWN_TO_LM_STUDIO,
    "/v1/models": {"object": "list", "data": [{"id": "qwen/qwen3.8-27b", "owned_by": "organization_owner"}]},
}
OLDER_LM_STUDIO = {
    "/api/v0/models": {
        "object": "list",
        "data": [
            {"id": "gemma-3-27b-it", "type": "vlm", "state": "not-loaded", "max_context_length": 131072},
            {"id": "nomic", "type": "embeddings", "state": "not-loaded"},
        ],
    },
    "/api/v1/models": UNKNOWN_TO_LM_STUDIO,
    "/api/tags": UNKNOWN_TO_LM_STUDIO,
}
LLAMA_CPP_LIST = {
    "models": [{"name": "gemma", "model": "gemma", "capabilities": ["completion"]}],
    "object": "list",
    "data": [{"id": "gemma", "object": "model", "owned_by": "llamacpp", "meta": None}],
}
LLAMA_CPP = {"/v1/models": LLAMA_CPP_LIST, "/api/tags": LLAMA_CPP_LIST}
VLLM = {
    "/v1/models": {
        "object": "list",
        "data": [{"id": "Qwen/Qwen3.8-27B", "object": "model", "owned_by": "vllm", "max_model_len": 40960}],
    }
}


def play(server: ModelServer, answers: dict, status: int = 200) -> None:
    for path, answer in answers.items():
        server.on(path, reply(answer, status))


@pytest.fixture(autouse=True)
def only_the_test_server(server, monkeypatch):
    """What the developer runs on the real ports must not decide a test."""
    monkeypatch.setattr(discovery, "PORTS", (server.port,))
    monkeypatch.setattr(discovery, "SECONDS", 2)
    monkeypatch.setenv("OLLAMA_HOST", server.url)


# ---- keys ----


async def test_a_key_in_the_environment_is_offered_with_its_provider(http, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-0123456789")
    openai = PRESETS["openai"]
    assert await detect(http, []) == [Found("openai", "OpenAI", openai.base_url, key_env="OPENAI_API_KEY")]


async def test_a_key_in_the_env_file_of_podium_counts_too(http):
    config.ENV_FILE.write_text("ANTHROPIC_API_KEY=sk-ant-0123456789\nOPENAI_API_KEY= # your key here\n")
    assert [found.preset for found in await detect(http, [])] == ["anthropic"]


async def test_both_names_of_googles_key_are_known_and_it_is_offered_once(http, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "AIza-1")
    assert [found.key_env for found in await detect(http, [])] == ["GOOGLE_API_KEY"]
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-2")
    assert [found.key_env for found in await detect(http, [])] == ["GEMINI_API_KEY"]


async def test_a_variable_with_the_key_of_another_company_is_not_offered(http, monkeypatch):
    """Many programs only read OPENAI_API_KEY, so people put the key of a gateway there."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-or-v1-0123456789")
    assert await detect(http, []) == []


async def test_a_provider_that_is_connected_is_not_offered_again(http, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-0123456789")
    monkeypatch.setenv("MISTRAL_API_KEY", "0123456789")
    found = await detect(http, [("openai", "https://my-gateway.example.com/v1")])
    assert [one.preset for one in found] == ["mistral"]


async def test_a_key_that_still_needs_an_address_is_not_ready_to_use(http, monkeypatch):
    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "0123456789")
    assert await detect(http, []) == []


async def test_nothing_is_sent_to_a_provider_or_with_a_key(server, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-0123456789")
    asked = []

    def note(request: httpx2.Request) -> httpx2.Response:
        asked.append(request)
        return httpx2.Response(404)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(note)) as http:
        assert [found.preset for found in await detect(http, [])] == ["openai"]
    assert {request.url.host for request in asked} == {"127.0.0.1"}
    assert not any("authorization" in request.headers for request in asked)


# ---- runtimes ----


@pytest.mark.parametrize(
    ("answers", "preset", "path", "models"),
    [
        pytest.param(OLLAMA, "ollama", "", 1, id="Ollama"),
        pytest.param(OLLAMA_0_40, "ollama", "", 1, id="Ollama, whose embedding model does not chat"),
        pytest.param(EMPTY_OLLAMA, "ollama", "", 0, id="Ollama without a model"),
        pytest.param(LM_STUDIO, "lmstudio", "/v1", 1, id="LM Studio, whose embedding model does not chat"),
        pytest.param(OLDER_LM_STUDIO, "lmstudio", "/v1", 1, id="LM Studio before 0.4"),
        pytest.param(LLAMA_CPP, "llamacpp", "/v1", 1, id="llama.cpp, which also speaks a little Ollama"),
        pytest.param(VLLM, "vllm", "/v1", 1, id="vLLM"),
    ],
)
async def test_a_runtime_is_recognised_by_its_answer_on_any_port(server, http, answers, preset, path, models):
    play(server, answers)
    expected = Found(preset, PRESETS[preset].name, server.url + path, models=models)
    assert await detect(http, []) == [expected]


async def test_abilities_in_a_shape_nobody_knows_do_not_hide_a_runtime(server, http):
    play(server, {"/api/tags": {"models": [{"name": "odd", "capabilities": 5}]}})
    assert [found.models for found in await detect(http, [])] == [1]


async def test_llama_cpp_is_recognised_while_it_still_loads_its_model(server, http):
    loading = {"error": {"message": "Loading model", "type": "unavailable_error", "code": 503}}
    play(server, dict.fromkeys(discovery.PATHS, loading), status=503)
    assert await detect(http, []) == [Found("llamacpp", "llama.cpp", server.url + "/v1")]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(reply(b"<!doctype html><title>My app</title>", headers={"Content-Type": "text/html"}), id="page"),
        pytest.param(reply({"error": {"message": "Not Found"}}, 404), id="not found"),
        pytest.param(reply({"error": "Unauthorized"}, 401), id="closed"),
        pytest.param(reply({"object": "list", "data": [{"id": "some-model", "owned_by": "me"}]}), id="another server"),
        pytest.param(reply({"object": "list", "data": ["text", None], "models": {"a": 1}}), id="other shapes"),
        pytest.param(reply(["a", "list"]), id="list"),
        pytest.param(reply(b"[" * 100_000), id="endless nesting"),
        pytest.param(reply(b"\xff\xfe\x00"), id="noise"),
        pytest.param(reply({}, 302, headers={"Location": "http://127.0.0.1:9/"}), id="leads elsewhere"),
        pytest.param(NOTHING, id="hangs up"),
    ],
)
async def test_anything_else_that_runs_here_is_left_alone(server, http, answer):
    for path in discovery.PATHS:
        server.on(path, answer)
    assert await detect(http, []) == []


async def test_a_port_where_nothing_listens_is_no_problem(http, monkeypatch):
    async with ModelServer() as gone:
        port = gone.port
    monkeypatch.setattr(discovery, "PORTS", (port,))
    monkeypatch.setenv("OLLAMA_HOST", f"127.0.0.1:{port}")
    assert await detect(http, []) == []


async def test_all_places_are_asked_at_once_and_a_slow_one_is_not_waited_for(server, http, monkeypatch):
    monkeypatch.setattr(discovery, "SECONDS", 0.05)
    async with ModelServer() as slow:
        monkeypatch.setattr(discovery, "PORTS", (slow.port, server.port))
        for path in discovery.PATHS:
            slow.on(path, reply(OLLAMA["/api/tags"], wait=30))
        play(server, VLLM)
        started = time.perf_counter()
        found = await detect(http, [])
        assert time.perf_counter() - started < 1
    assert [one.preset for one in found] == ["vllm"]


@pytest.mark.parametrize(
    "address",
    ["http://127.0.0.1:{port}", "http://localhost:{port}/v1", "http://[::1]:{port}/", "HTTP://LocalHost:{port}"],
)
async def test_a_runtime_that_is_connected_is_not_offered_again(server, http, address):
    play(server, OLLAMA)
    assert await detect(http, [("custom", address.format(port=server.port))]) == []
    assert server.received == [], "nobody has to be asked for that"


async def test_the_same_computer_on_another_port_is_another_place(server, http):
    play(server, OLLAMA)
    assert len(await detect(http, [("ollama", f"http://127.0.0.1:{server.port + 1}")])) == 1


@pytest.mark.parametrize(
    "value",
    ["127.0.0.1:{port}", "http://localhost:{port}/", ":{port}", "0.0.0.0:{port}", "[::]:{port}", '"127.0.0.1:{port}"'],
)
async def test_ollama_is_found_where_ollama_host_says(server, http, monkeypatch, value):
    monkeypatch.setattr(discovery, "PORTS", ())
    monkeypatch.setenv("OLLAMA_HOST", value.format(port=server.port))
    play(server, OLLAMA)
    [found] = await detect(http, [])
    assert found.preset == "ollama" and httpx2.URL(found.base_url).port == server.port


@pytest.mark.parametrize(
    ("value", "address"),
    [
        ("", "http://127.0.0.1:11434"),
        ("192.168.1.20", "http://192.168.1.20:11434"),
        ("big-machine.local", "http://big-machine.local:11434"),
        ("http://big-machine.local", "http://big-machine.local"),
        ("https://big-machine.local/ollama/", "https://big-machine.local/ollama"),
    ],
)
async def test_ollama_host_is_read_the_way_ollama_reads_it(monkeypatch, value, address):
    monkeypatch.setattr(discovery, "PORTS", ())
    monkeypatch.setenv("OLLAMA_HOST", value)
    asked = []

    def note(request: httpx2.Request) -> httpx2.Response:
        asked.append(str(request.url))
        return httpx2.Response(404)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(note)) as http:
        assert await detect(http, []) == []
    assert f"{address}/api/tags" in asked


async def test_an_ollama_host_that_makes_no_sense_changes_nothing(server, http, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:not-a-port")
    play(server, OLLAMA)
    assert [found.base_url for found in await detect(http, [])] == [server.url]


async def test_looking_around_never_calls_the_internet(monkeypatch):
    monkeypatch.setattr(discovery, "PORTS", ())
    monkeypatch.setenv("OLLAMA_HOST", "https://ollama.com")

    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError(f"asked {request.url}")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(refuse)) as http:
        assert await detect(http, []) == []


async def test_the_best_known_come_first(server, http, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_0123456789")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-0123456789")
    play(server, OLLAMA)
    assert [found.preset for found in await detect(http, [])] == ["openai", "ollama", "groq"]


async def test_hosted_podium_does_not_show_the_server_it_runs_on(server, http, monkeypatch):
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-0123456789")
    play(server, OLLAMA)
    assert await detect(http, []) == []
    assert server.received == []
