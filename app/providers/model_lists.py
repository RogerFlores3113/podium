"""Where each provider has its model list, and what that list says about a model.

A reader sets only what its list really says. What is set here counts more than the catalog that ships with
Podium, so a guess would hide something that is known.
"""

import math
import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2

from app.providers.base import ModelInfo, Price, ProviderError, Reasoning, Target
from app.providers.http import bearer, get_json, post_json, refusal

Row = dict[str, Any]
Reader = Callable[[Row], dict[str, Any] | None]  # what is known of one model. None: it cannot be asked.
MOST_MODELS = 10_000  # of one list. The longest real ones have a thousand, and everybody waits while one is read.


@dataclass(frozen=True, slots=True)
class Place:
    """An address with models, seen from the base address. `entries` is the name they stand under."""

    path: str
    read: Reader
    entries: str = "data"


@dataclass(frozen=True, slots=True)
class Lists:
    """`places` are asked in turn until one has a list.

    `proof` only answers when key and base address are right. It is asked first where the list is open to
    everyone or lies elsewhere. Where no such address is known, `knock` shows whether the key is let in.
    `levels` is where a runtime tells how hard the one model in its memory can think. `more` has models of other
    kinds, and `unlisted` are ids that stand in none of the lists.
    """

    places: tuple[Place, ...]
    proof: str = ""
    knock: bool = False
    levels: str = ""
    more: tuple[Place, ...] = ()
    unlisted: tuple[str, ...] = ()


async def list_models(http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
    """What the account or runtime offers right now, in the order of its own list.

    A wrong key raises, also where the list is open to everyone. A server without a list gives an empty one.
    """
    lists = LISTS.get(target.preset, PLAIN)
    if lists.knock:
        await _knock(http, target)
    if lists.proof and _is_theirs(target, lists.proof):
        await _get(http, target, lists.proof)
    models = await _first_list(http, target, lists.places)
    if lists.levels and len(models) == 1:
        models = [await _with_levels(http, target, models[0], lists.levels)]
    for place in lists.more:
        with suppress(ProviderError):  # the models to chat with are there already
            models += await _list_at(http, target, place)
    models += [ModelInfo(id=model_id, kind=kind_by_name(model_id)) for model_id in lists.unlisted]
    return list({model.id: model for model in models}.values())


# ---- asking ----


async def _get(http: httpx2.AsyncClient, target: Target, path: str) -> Any:
    return await get_json(http, target, _address(target, path), headers=bearer(target))


def _address(target: Target, path: str) -> str:
    return path if "://" in path else f"{target.base_url}/{path}"


def _is_theirs(target: Target, path: str) -> bool:
    """The key is only shown to the company it was entered for, also when that has several addresses."""
    host = httpx2.URL(_address(target, path)).host
    return f".{httpx2.URL(target.base_url).host}".endswith(f".{host}")


async def _knock(http: httpx2.AsyncClient, target: Target) -> None:
    """Asks a question without a word in it, which costs nothing. The key is looked at before the question is."""
    try:
        await post_json(http, target, _address(target, "chat/completions"), {}, headers=bearer(target))
    except ProviderError as error:
        if error.kind == "bad_key":
            raise


async def _first_list(http: httpx2.AsyncClient, target: Target, places: tuple[Place, ...]) -> list[ModelInfo]:
    """The best list comes first. Older versions of a server have only the others."""
    if not places:
        return []
    place, *others = places
    try:
        return await _list_at(http, target, place)
    except ProviderError as error:
        if error.status is None or error.kind == "bad_key":
            raise
        if others:
            return await _first_list(http, target, tuple(others))
        if error.status not in (404, 405):
            raise
    await _look_behind_the_version(http, target)
    return []


async def _look_behind_the_version(http: httpx2.AsyncClient, target: Target) -> None:
    """Many people leave out the /v1 at the end of an address. Then there is a list, only not where we looked."""
    try:
        await _get(http, target, "v1/models")
    except ProviderError:
        return
    text = f"{target.name} has its models at {target.base_url}/v1. Correct the address in Settings."
    raise ProviderError("unknown_model", text, status=404)


async def _list_at(http: httpx2.AsyncClient, target: Target, place: Place) -> list[ModelInfo]:
    answer = await _get(http, target, place.path)
    rows = answer.get(place.entries, answer) if isinstance(answer, dict) else answer
    if rows is None:
        return []
    if not isinstance(rows, list):
        raise refusal(target, 200, {}, b"")
    return _read(target, rows[:MOST_MODELS], place.read)


def _read(target: Target, rows: list, read: Reader) -> list[ModelInfo]:
    """Every model once. An entry nobody can make sense of must not hide the others.

    When there is no other, this is not an empty list but a failure, which leaves the last good list as it is.
    """
    models: dict[str, ModelInfo] = {}
    understood = False
    for row in rows:
        with suppress(AttributeError, KeyError, TypeError, ValueError):
            if facts := read(row):
                known = {name: value for name, value in facts.items() if value is not None}
                if known.get("name") == known["id"]:
                    del known["name"]  # the catalog may have a better one
                models.setdefault(known["id"], ModelInfo(**known))
            understood = True
    if rows and not understood:
        raise refusal(target, 200, {}, b"")
    return list(models.values())


async def _with_levels(http: httpx2.AsyncClient, target: Target, model: ModelInfo, path: str) -> ModelInfo:
    with suppress(ProviderError, AttributeError):
        levels = (await _get(http, target, path)).get("chat_template_caps", {}).get("reasoning_effort_levels")
        if levels:
            return model.model_copy(update={"reasoning": _reasoning(levels)})
    return model


# ---- words that lists use ----

PER_TOKEN = 1_000_000  # from dollars per token to dollars per million
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
OFF = {"off", "none"}

_KINDS = {
    **dict.fromkeys(("chat", "completion_chat", "text", "text-generation", "llm", "vlm", "responses"), "chat"),
    **dict.fromkeys(("embed", "embedding", "embeddings"), "embedding"),
    **dict.fromkeys(("image", "text-to-image", "image_generation"), "image"),
    **dict.fromkeys(
        ("transcription", "transcriptions", "transcribe", "audio_transcription", "automatic-speech-recognition"),
        "transcription",
    ),
}
# For lists that have nothing but names in them. The first that fits counts.
_NAMES = {
    "other": re.compile(
        r"\btts|moderation|rerank|realtime|\blive\b|\baudio\b|diarize|\bsora|video|\bocr\b|decision|decider"
        r"|davinci|babbage|turbo-instruct"
    ),
    "transcription": re.compile(r"whisper|transcri"),
    "embedding": re.compile(r"embed|\bbge-|\be5-|\bgte-|minilm"),
    "image": re.compile(r"-image\b|nano-banana|dall-e|\bflux|stable-diffusion|imagine"),
}


def _kind(words: Any) -> str | None:
    """What a model is, from what its list says that it does or puts out. None when the list does not say."""
    kinds = [_KINDS.get(word, "other") for word in words or [] if word]
    return next((kind for kind in ("chat", "embedding", "image", "transcription", "other") if kind in kinds), None)


def kind_by_name(model_id: str) -> str | None:
    """Only what cannot chat. A name never proves that a model can."""
    return next((kind for kind, words in _NAMES.items() if words.search(model_id.lower())), None)


def _kind_by_outputs(model_id: str, puts_out: Any) -> str | None:
    """A model that answers with words and pictures can be for either, and the catalog knows for which."""
    if isinstance(puts_out, list) and "text" in puts_out and "image" in puts_out:
        return kind_by_name(model_id)
    return _kind(puts_out) or kind_by_name(model_id)


def _table(row: Row, name: str) -> Row:
    value = row.get(name)
    return value if isinstance(value, dict) else {}


def _has(words: Any, wanted: str) -> bool | None:
    return wanted in words if isinstance(words, list) else None


def _count(*values: Any) -> int | None:
    """The first one that is a number of something. Lists write 0 or null when they do not know."""
    return next((int(value) for value in values if isinstance(value, int | float) and 0 < value < math.inf), None)


def _day(value: Any) -> str | None:
    """2026-12-24, from seconds since 1970 or from a longer text. None for a number that is no day."""
    if not value:
        return None
    if isinstance(value, str):
        return value[:10]
    with suppress(OverflowError, OSError, ValueError):
        return datetime.fromtimestamp(value, UTC).date().isoformat()
    return None


def _price(scale: float, **amounts: Any) -> Price | None:
    """`scale` turns the numbers of a list into dollars per million tokens. Below zero means that a price varies."""
    dollars = {}
    for name, amount in amounts.items():
        with suppress(TypeError, ValueError):
            if 0 <= (value := round(float(amount) * scale, 6)) < math.inf:
                dollars[name] = value
    return Price(**dollars) if {"input", "output"} <= dollars.keys() else None


def _reasoning(levels: Any, default: str | None = None, can_turn_off: bool = False) -> Reasoning | None:
    """None when the list does not say. Some lists have a word for "off" among the levels.

    A level that is new to us is left out, because its place in the order is not known.
    """
    if not isinstance(levels, list):
        return None
    efforts = [effort for effort in EFFORTS if effort in levels]
    usual = "none" if default in OFF else default
    return Reasoning(
        efforts=efforts,
        default=usual if usual in (*efforts, "none") else None,
        can_turn_off=can_turn_off or any(level in OFF for level in levels),
    )


# ---- one entry of each list ----


def _plain(row: Row) -> dict:
    """The names most servers use. Many of them say only some of this, and OpenAI nothing but the id."""
    design, prices = _table(row, "architecture"), _table(row, "pricing")
    reads = row.get("input_modalities") or design.get("input_modalities")
    puts_out = row.get("output_modalities") or design.get("output_modalities")
    can = row.get("supported_features") or row.get("supported_parameters")
    return {
        "id": row["id"],
        "name": row.get("name") or row.get("display_name"),
        "kind": _kind_by_outputs(row["id"], puts_out),
        "context": _count(row.get("context_length"), row.get("context_window"), row.get("max_model_len")),
        "max_output": _count(row.get("max_completion_tokens"), row.get("max_output_tokens")),
        "images": _has(reads, "image"),
        "tools": _has(can, "tools"),
        "reasoning": Reasoning() if _has(can, "reasoning") else None,  # it thinks, but nobody says how to set that
        "price": _price(
            PER_TOKEN,
            input=prices.get("prompt"),
            output=prices.get("completion"),
            cached=prices.get("input_cache_read"),
            cache_write=prices.get("input_cache_write"),
        ),
        "ends": _day(row.get("shutdown_date")),
    }


def _openrouter(row: Row) -> dict | None:
    if row["id"].endswith(":batch"):
        return None
    context, longest = row.get("context_length"), _table(row, "top_provider").get("max_completion_tokens")
    made_up = longest and context and longest == context * 9 // 10
    return _plain(row) | {
        "max_output": None if made_up else _count(longest),
        "pdfs": _has(_table(row, "architecture").get("input_modalities"), "file"),
        "tools": _has(row.get("supported_parameters"), "tools"),
        "reasoning": _openrouter_reasoning(row),
        "released": _day(row.get("created")),
        "ends": _day(row.get("expiration_date")),
    }


def _openrouter_reasoning(row: Row) -> Reasoning | None:
    how = _table(row, "reasoning")
    if not how:
        return None
    default = how.get("default_effort") if how.get("default_enabled", True) else "none"
    any_level = ["low", "medium", "high"]  # what null stands for
    return _reasoning(how.get("supported_efforts") or any_level, default, can_turn_off=not how.get("mandatory"))


def _groq(row: Row) -> dict | None:
    return None if row.get("active") is False else _plain(row)


def _mistral(row: Row) -> dict:
    """`name` is the id of the version behind an alias, and not a name for people."""
    can = _table(row, "capabilities")
    thinks = Reasoning() if can.get("reasoning") else None
    return {
        "id": row["id"],
        "kind": _kind([ability for ability, given in can.items() if given]),
        "context": _count(row.get("max_context_length")),
        "images": can.get("vision"),
        "tools": can.get("function_calling"),
        "reasoning": thinks and (_reasoning(row.get("reasoning_efforts")) or thinks),
        "released": _day(row.get("released_at")),
        "ends": _day(row.get("deprecation")),
    }


def _nvidia(row: Row) -> dict:
    """Each of its models for pictures has an address and a form of its own, which Podium does not know."""
    facts = _plain(row)
    return facts | ({"kind": "other"} if facts["kind"] == "image" else {})


def _deepseek(row: Row) -> dict:
    levels = _table(row, "effort").get("supported_levels")
    return _plain(row) | {"reasoning": _reasoning(levels, can_turn_off=True)}


def _xai(row: Row) -> dict:
    """PDFs only work there after an upload, which Podium does not do."""
    prices = {
        "input": row.get("prompt_text_token_price"),
        "output": row.get("completion_text_token_price"),
        "cached": row.get("cached_prompt_text_token_price"),
    }
    return _plain(row) | {
        "context": _count(row.get("max_prompt_length")),
        "pdfs": False,
        "price": _price(1 / 10_000, **prices),
    }


def _together(row: Row) -> dict:
    prices = _table(row, "pricing")
    return _plain(row) | {
        "kind": _kind([row.get("type")]),
        "price": _price(1, input=prices.get("input"), output=prices.get("output"), cached=prices.get("cached_input")),
    }


def _fireworks(row: Row) -> dict | None:
    """The same model comes again for every faster or cheaper way to run it. Those need a field of their own."""
    if row.get("service_tier") or row.get("usage_identifier"):
        return None
    prices = {price["sku"].lower(): price["amount"] for price in row.get("pricing") or []}
    return _plain(row) | {
        "price": _price(
            1,
            input=prices.get("llm input tokens (uncached)"),
            output=prices.get("llm output tokens"),
            cached=prices.get("llm input tokens (cached)"),
        )
    }


def _cerebras(row: Row) -> dict | None:
    """The limits in this list are those of the free plan, so they are left to the catalog."""
    if row.get("deprecated"):
        return None
    facts, can = _plain(row), _table(row, "capabilities")
    undecided = facts["price"] == Price(input=0, output=0)
    return facts | {
        "images": can.get("vision"),
        "tools": can.get("tools"),
        "reasoning": Reasoning() if can.get("reasoning") else None,
        "price": None if undecided else facts["price"],
    }


def _huggingface(row: Row) -> dict | None:
    """Several companies run each model. A request goes to one that can do what is asked."""
    hosts = [host for host in row["providers"] if host.get("status") == "live"]
    if not hosts:
        return None
    tools = [host["supports_tools"] for host in hosts if host.get("supports_tools") is not None]
    prices = [_table(host, "pricing") for host in hosts]
    offers = [_price(1, input=p.get("input"), output=p.get("output"), cached=p.get("input_cache_read")) for p in prices]
    return _plain(row) | {
        "context": max((_count(host.get("context_length")) or 0 for host in hosts), default=0) or None,
        "tools": any(tools) if tools else None,
        "price": min(filter(None, offers), key=lambda price: price.input + price.output, default=None),
    }


def _deepinfra(row: Row) -> dict | None:
    """Prices are in cents. Those for the cache are a part of the price for input."""
    ends = _day(row.get("deprecated"))
    if ends and ends <= datetime.now(UTC).date().isoformat():
        return None
    prices, tags = _table(row, "pricing"), row.get("tags")
    lasting = prices.get("discount") if not prices.get("discount_ends_at") else None
    into = prices.get("cents_per_input_token") or 0
    parts = {
        "cached": prices.get("rate_per_input_token_cached"),
        "cache_write": prices.get("rate_per_input_token_cache_write"),
    }
    return {
        "id": row["model_name"],
        "kind": _kind([row.get("type")]),
        "context": _count(row.get("max_tokens")),
        "images": _has(tags, "multimodal"),
        "tools": _has(tags, "tools"),
        "reasoning": Reasoning() if _has(tags, "reasoning") else None,
        "price": _price(
            PER_TOKEN / 100 * (1 - (lasting or 0)),
            input=prices.get("cents_per_input_token"),
            output=prices.get("cents_per_output_token"),
            **{name: into * part for name, part in parts.items() if part is not None},
        ),
        "ends": ends,
    }


def _cohere(row: Row) -> dict:
    return {"id": row["name"], "kind": _kind(row.get("endpoints")), "context": _count(row.get("context_length"))}


def _perplexity(row: Row) -> dict:
    prices = _table(row, "pricing")
    return _plain(row) | {
        "price": _price(
            1,
            input=prices.get("input"),
            output=prices.get("output"),
            cached=prices.get("cache_read"),
            cache_write=prices.get("cache_write"),
        )
    }


def _lm_studio(row: Row) -> dict:
    """A model in memory reads only as much as it was loaded with, often far less than it could."""
    running, can = row.get("loaded_instances") or [], _table(row, "capabilities")
    thinking = _table(can, "reasoning")
    used = [_table(instance, "config").get("context_length") for instance in running]
    return {
        "id": row["key"],
        "name": row.get("display_name"),
        "kind": _kind([row.get("type")]),
        "context": _count(*used, row.get("max_context_length")),
        "images": can.get("vision"),
        "tools": can.get("trained_for_tool_use"),
        "reasoning": _reasoning(thinking.get("allowed_options"), thinking.get("default")),
        "loaded": bool(running),
        "size": _count(row.get("size_bytes")),
    }


def _older_lm_studio(row: Row) -> dict:
    return {
        "id": row["id"],
        "kind": _kind([row["type"]]),
        "context": _count(row.get("max_context_length")),
        "images": row["type"] == "vlm",
        "loaded": row.get("state") == "loaded",
    }


def _llama_cpp(row: Row) -> dict:
    """The id is often the path of a file. It says "text" of every model, also of those that only embed."""
    facts, meta, state = _plain(row), _table(row, "meta"), _table(row, "status").get("value")
    return facts | {
        "name": re.split(r"[/\\]", row["id"])[-1].removesuffix(".gguf"),
        "kind": kind_by_name(row["id"]) if facts["kind"] == "chat" else facts["kind"],
        "context": _count(meta.get("n_ctx"), facts["context"]),
        "loaded": state == "loaded" if state else bool(meta),
        "size": _count(meta.get("size")),
    }


def _litellm(row: Row) -> dict:
    """It also says false when it does not know."""
    thinks = Reasoning() if row.get("supports_reasoning") else None
    return {
        "id": row.get("model_group") or row["id"],
        "kind": _kind([row.get("mode")]) or kind_by_name(row.get("model_group") or row["id"]),
        "context": _count(row.get("max_input_tokens")),
        "max_output": _count(row.get("max_output_tokens")),
        "images": row.get("supports_vision") or None,
        "tools": row.get("supports_function_calling") or None,
        "reasoning": thinks and (_reasoning(row.get("supported_reasoning_efforts") or None) or thinks),
        "price": _price(PER_TOKEN, input=row.get("input_cost_per_token"), output=row.get("output_cost_per_token")),
    }


# ---- where the lists are ----

PLAIN = Lists((Place("models", _plain),))

LISTS = {
    "openrouter": Lists(
        (Place("models?output_modalities=text,embeddings,image,transcription", _openrouter),), proof="key"
    ),
    "groq": Lists((Place("models", _groq),)),
    "mistral": Lists((Place("models", _mistral),)),
    "deepseek": Lists((Place("models", _deepseek),)),
    "xai": Lists(
        (Place("language-models", _xai, "models"), Place("models", _plain)),
        more=(Place("image-generation-models", _plain, "models"),),
        unlisted=("grok-voice-transcribe-2.0",),
    ),
    "together": Lists((Place("models", _together),)),
    "fireworks": Lists((Place("../../v1/serverless/models", _fireworks), Place("models", _plain))),
    "cerebras": Lists((Place("../public/v1/models", _cerebras), Place("models", _plain)), proof="models"),
    "huggingface": Lists((Place("models", _huggingface),), proof="https://huggingface.co/api/whoami-v2"),
    "cohere": Lists((Place("../../v1/models?page_size=1000", _cohere, "models"), Place("models", _plain))),
    "nvidia": Lists((Place("models", _nvidia),), knock=True),
    "deepinfra": Lists((Place("../../models/list", _deepinfra), Place("models", _plain)), knock=True),
    "perplexity": Lists((Place("models", _perplexity),)),
    "azure": Lists((), proof="models"),  # its list has models, and requests need the name of a deployment
    "lmstudio": Lists(
        (
            Place("../api/v1/models", _lm_studio, "models"),
            Place("../api/v0/models", _older_lm_studio),
            Place("models", _plain),
        ),
        proof="models",
    ),
    "llamacpp": Lists((Place("models", _llama_cpp),), levels="../props"),
    "litellm": Lists((Place("../model_group/info", _litellm), Place("models", _litellm))),
}
