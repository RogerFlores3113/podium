"""The list of providers Podium knows, and whose key a person pasted."""

import re
from itertools import permutations
from typing import get_args
from urllib.parse import urlsplit

import pytest

from app.migrations.versions.c4d8e2f6a1b3_personal_harness import CONNECTIONS
from app.providers import MODULES
from app.providers.base import Protocols
from app.providers.catalog import known
from app.providers.presets import PRESETS, preset_for_key

EVERY = pytest.mark.parametrize("preset", PRESETS.values(), ids=PRESETS)


@EVERY
def test_every_preset_can_be_shown_and_called(preset):
    assert preset.name
    assert preset.protocol in get_args(Protocols) and preset.protocol in MODULES
    assert preset.base_url or preset.address_example, "the person has to know what to enter"
    assert re.fullmatch(r"[a-z-]{1,50}", preset.id)


@EVERY
def test_addresses_are_complete_and_only_local_runtimes_go_without_encryption(preset):
    for address in filter(None, (preset.base_url, preset.address_example, preset.key_url)):
        parts = urlsplit(address)
        assert parts.scheme == ("http" if preset.local else "https") and parts.netloc
        assert not address.endswith("/")


@EVERY
def test_a_provider_that_needs_a_key_says_which_variable_may_hold_it(preset):
    assert (preset.key == "needed") == bool(preset.key_env)
    assert all(re.fullmatch(r"[A-Z_]+", name) for name in preset.key_env)


def test_the_providers_most_people_have_come_first_and_any_address_comes_last():
    order = list(PRESETS)
    assert order[:3] == ["openai", "anthropic", "google"]
    assert order[-1] == "custom"


def test_connections_made_from_old_keys_match_their_preset():
    for name, (_, protocol, base_url) in CONNECTIONS.items():
        assert (PRESETS[name].protocol, PRESETS[name].base_url) == (protocol, base_url)


@pytest.mark.parametrize(
    ("key", "owner"),
    [
        ("sk-ant-api03-abc", "anthropic"),
        ("sk-or-v1-abc", "openrouter"),
        ("sk-proj-abc", "openai"),
        ("AIzaSyAbc", "google"),
        ("AQ.Ab8Abc", "google"),
        ("gsk_abc", "groq"),
        ("xai-abc", "xai"),
        ("pplx-abc", "perplexity"),
        ("hf_abc", "huggingface"),
        ("nvapi-abc", "nvidia"),
        ("  sk-ant-api03-abc\n", "anthropic"),
    ],
)
def test_a_pasted_key_tells_its_provider(key, owner):
    assert preset_for_key(key).id == owner


@pytest.mark.parametrize("key", ["sk-0123456789abcdef", "0123456789abcdef", "", "   ", "please-use-sk-ant-api03"])
def test_a_key_that_could_belong_to_several_providers_tells_nothing(key):
    assert preset_for_key(key) is None


def test_no_two_providers_claim_the_same_key():
    claims = [prefix for preset in PRESETS.values() for prefix in preset.key_prefixes]
    assert not [(one, other) for one, other in permutations(claims, 2) if one.startswith(other)]


@EVERY
def test_suggested_models_are_real_ones(preset):
    kinds = {model.id: model.kind for model in known(preset.id)}
    suggested = {"chat": preset.first_model, "image": preset.image_model, "transcription": preset.transcription_model}
    assert {kind: kinds[model_id] for kind, model_id in suggested.items() if model_id} == {
        kind: kind for kind, model_id in suggested.items() if model_id
    }


def test_whoever_makes_models_has_one_to_start_with():
    makers = {preset.id for preset in PRESETS.values() if preset.first_model}
    assert makers == {
        "openai",
        "anthropic",
        "google",
        "xai",
        "deepseek",
        "mistral",
        "cohere",
        "moonshot",
        "zai",
    }


@EVERY
def test_a_provider_with_models_for_pictures_or_dictation_suggests_one(preset):
    """Else the newest one would be taken, which can be an odd one. The others have only a handful to choose from."""
    kinds = [model.kind for model in known(preset.id)]
    assert bool(preset.image_model) or kinds.count("image") < 6
    assert bool(preset.transcription_model) or kinds.count("transcription") < 3
