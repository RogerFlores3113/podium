"""What this computer has to offer: keys in the environment, and runtimes that answer.

Only places on this computer and the network around it are asked, and no key is sent anywhere.
"""

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import httpx2

from app.config import environment_value, settings
from app.providers.http import is_local
from app.providers.presets import PRESETS, Preset, preset_for_key

PORTS = (11434, 1234, 8080, 8000)  # of Ollama, LM Studio, llama.cpp and vLLM, unless somebody changed them
PATHS = ("/v1/models", "/api/tags", "/api/v1/models", "/api/v0/models")
SECONDS = 0.4


@dataclass(frozen=True, slots=True)
class Found:
    preset: str
    name: str
    base_url: str
    key_env: str | None = None
    models: int | None = None  # how many can chat, where that is known


async def detect(http: httpx2.AsyncClient, connected: Iterable[tuple[str, str]]) -> list[Found]:
    """What can be used at once. `connected`: preset and address of what is there already."""
    if settings.hosted:  # this computer is not the person's
        return []
    connected = list(connected)
    runtimes = await _runtimes(http, {_place(address) for _, address in connected})
    order = list(PRESETS)
    return sorted(_keys({preset for preset, _ in connected}) + runtimes, key=lambda found: order.index(found.preset))


def _keys(connected: set[str]) -> list[Found]:
    found = []
    for preset in PRESETS.values():
        key_env = next((name for name in preset.key_env if _is_key_of(preset, environment_value(name))), None)
        if key_env and preset.base_url and preset.id not in connected:
            found.append(Found(preset.id, preset.name, preset.base_url, key_env=key_env))
    return found


def _is_key_of(preset: Preset, value: str) -> bool:
    """Many programs only read OPENAI_API_KEY, so people put keys of other companies there."""
    return bool(value) and preset_for_key(value) in (None, preset)


# ---- runtimes ----


async def _runtimes(http: httpx2.AsyncClient, connected: set[tuple[str, int]]) -> list[Found]:
    addresses = {_place(address): address for address in (*_ollama_host(), *_usual_addresses())}
    asked = [_ask(http, address) for place, address in addresses.items() if place not in connected]
    return [found for found in await asyncio.gather(*asked) if found]


def _usual_addresses() -> list[str]:
    return [f"http://127.0.0.1:{port}" for port in PORTS]


def _ollama_host() -> list[str]:
    """Where OLLAMA_HOST says that Ollama is. It holds a name, a port, both, or a whole address."""
    value = environment_value("OLLAMA_HOST").strip("\"'")
    whole = "://" in value
    try:
        url = httpx2.URL(value if whole else f"http://{value}")
    except httpx2.InvalidURL:
        return []
    host = "127.0.0.1" if url.host in ("", "0.0.0.0", "::") else url.host  # what to listen on, not where to ask
    address = str(url.copy_with(host=host, port=url.port or (None if whole else 11434))).rstrip("/")
    return [address] if is_local(address) else []


def _place(address: str) -> tuple[str, int]:
    """Two addresses with the same place lead to the same server. This computer has more than one name."""
    url = httpx2.URL(address)
    host = "127.0.0.1" if url.host in ("localhost", "::1") else url.host
    return host, url.port or (443 if url.scheme == "https" else 80)


async def _ask(http: httpx2.AsyncClient, address: str) -> Found | None:
    answers = await asyncio.gather(*(_answer(http, address + path) for path in PATHS))
    runtime = _recognise(*answers)
    if runtime is None:
        return None
    preset, models = PRESETS[runtime[0]], runtime[1]
    return Found(preset.id, preset.name, address if preset.protocol == "ollama" else f"{address}/v1", models=models)


async def _answer(http: httpx2.AsyncClient, url: str) -> Any:
    """The JSON that comes back, with whatever status. None for everything else."""
    try:
        async with asyncio.timeout(SECONDS):
            return (await http.get(url)).json()
    except Exception:  # any program can stand there, and nothing it does may break this
        return None


def _recognise(openai: Any, ollama: Any, lm_studio: Any, older_lm_studio: Any) -> tuple[str, int | None] | None:
    """Which runtime gives these answers to PATHS, and how many models it has.

    The port says nothing, since people change it. llama.cpp comes before Ollama because it imitates it.
    """
    listed = _entries(openai, "data")
    if any(model.get("owned_by") == "llamacpp" for model in listed):
        return "llamacpp", len(listed)
    if _is_loading(openai):
        return "llamacpp", None
    if any(model.get("owned_by") == "vllm" for model in listed):
        return "vllm", len(listed)
    models = [model for model in _entries(lm_studio, "models") if "key" in model]
    models = models or [model for model in _entries(older_lm_studio, "data") if "state" in model]
    if models:
        return "lmstudio", sum(model.get("type") in ("llm", "vlm") for model in models)
    if isinstance(ollama, dict) and isinstance(ollama.get("models"), list):
        return "ollama", sum(_can_chat(model) for model in _entries(ollama, "models"))
    return None


def _can_chat(model: dict) -> bool:
    """Older versions of Ollama do not say what a model can do."""
    abilities = model.get("capabilities")
    return "completion" in abilities if isinstance(abilities, list) else True


def _entries(answer: Any, name: str) -> list[dict]:
    entries = answer.get(name) if isinstance(answer, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _is_loading(answer: Any) -> bool:
    """llama.cpp answers this to everything until its model is in memory."""
    error = answer.get("error") if isinstance(answer, dict) else None
    return isinstance(error, dict) and error.get("message") == "Loading model"
