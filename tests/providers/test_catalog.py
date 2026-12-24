"""What is known about models without asking: how the snapshot is made, and how it fills a live list."""

import json
from itertools import pairwise

import pytest

from app.providers import catalog
from app.providers.base import ModelInfo, Price, Reasoning
from app.providers.catalog import complete, known
from app.providers.presets import PRESETS
from scripts import update_catalog

LEVELS = ["minimal", "low", "medium", "high", "xhigh", "max"]


# ---- making the snapshot ----


@pytest.fixture
def clone(tmp_path):
    """A copy of models.dev with nothing in it but its licence. Add files with `clone.write(path, text)`."""

    class Clone:
        path = tmp_path / "models.dev"

        def write(self, name: str, text: str) -> None:
            file = self.path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text, encoding="utf-8")

        def facts(self, preset: str, model_id: str) -> dict:
            return update_catalog.catalog_from(self.path)[preset][model_id]

    clone = Clone()
    clone.write("LICENSE", "MIT License\n\nCopyright (c) Somebody\n")
    for preset in PRESETS.values():
        if preset.catalog:
            (clone.path / "providers" / preset.catalog / "models").mkdir(parents=True, exist_ok=True)
    return clone


LAB = """
name = "Big One"
description = "Left out of the snapshot"
release_date = "2026-11-17"
[modalities]
input = ["text", "image/png", "application/pdf"]
output = ["text"]
[capabilities]
tools = { supported = true }
reasoning = { supported = true }
[limit]
context = 1_000_000
output = 128_000
"""


def test_a_model_inherits_what_its_host_does_not_say(clone):
    clone.write("models/lab/big-one.toml", LAB)
    clone.write(
        "providers/groq/models/lab/big-one.toml",
        """
        base_model = "lab/big-one"
        name = "Big One Fast"
        [modalities]
        input = ["text"]
        [limit]
        output = 32_000
        """,
    )
    assert clone.facts("groq", "lab/big-one") == {
        "name": "Big One Fast",
        "context": 1_000_000,
        "max_output": 32_000,
        "images": False,
        "pdfs": False,
        "tools": True,
        "reasoning": {},
        "released": "2026-11-17",
    }


def test_what_a_host_takes_back_is_not_inherited(clone):
    clone.write("models/lab/big-one.toml", LAB)
    clone.write(
        "providers/groq/models/big-one.toml",
        """
        base_model = "lab/big-one"
        base_model_omit = ["limit.output", "capabilities.tools", "not.there"]
        """,
    )
    facts = clone.facts("groq", "big-one")
    assert "max_output" not in facts and "tools" not in facts
    assert facts["context"] == 1_000_000


def test_only_providers_with_a_preset_are_kept(clone):
    clone.write("models/lab/big-one.toml", LAB)
    clone.write("providers/unheard-of/models/big-one.toml", 'base_model = "lab/big-one"')
    clone.write("providers/xai/models/hidden.toml", 'base_model = "lab/big-one"\nv1_only = true')
    made = update_catalog.catalog_from(clone.path)
    assert set(made) == {preset.id for preset in PRESETS.values() if preset.catalog}
    assert not any(made.values())


@pytest.mark.parametrize(
    ("controls", "expected"),
    [
        ('supported = true, effort = ["none", "low", "high"]', {"efforts": ["low", "high"], "can_turn_off": True}),
        ('supported = true, toggle = true, effort = ["low", "max"]', {"efforts": ["low", "max"], "can_turn_off": True}),
        ("supported = true, toggle = true, budget = {}", {"can_turn_off": True}),
        ('supported = true, effort = ["default", "high", "disabled"]', {"efforts": ["high"]}),
        (
            'supported = true, effort = ["low", "medium"], default = { type = "effort", value = "medium" }',
            {"efforts": ["low", "medium"], "default": "medium"},
        ),
        (
            'supported = true, toggle = true, default = { type = "toggle", value = false }',
            {"can_turn_off": True, "default": "none"},
        ),
        (
            'supported = true, toggle = true, default = { type = "toggle", value = true }',
            {"can_turn_off": True},
        ),
        ("supported = true", {}),
        ("supported = false", None),
    ],
)
def test_ways_to_set_thinking(clone, controls, expected):
    clone.write("models/lab/big-one.toml", LAB)
    text = f'base_model = "lab/big-one"\n[capabilities]\nreasoning = {{ {controls} }}'
    clone.write("providers/groq/models/big-one.toml", text)
    assert clone.facts("groq", "big-one").get("reasoning") == expected


def test_thinking_is_taken_from_the_api_that_podium_calls(clone):
    clone.write("models/lab/big-one.toml", LAB)
    text = """
    base_model = "lab/big-one"
    [capabilities]
    reasoning = { supported = true, effort = ["low", "max"] }
    [api.responses]
    [api.chat-completions]
    capabilities = { reasoning = { supported = true, effort = ["low"] } }
    """
    clone.write("providers/openai/models/big-one.toml", text)
    clone.write("providers/groq/models/big-one.toml", text)
    assert clone.facts("openai", "big-one")["reasoning"]["efforts"] == ["low", "max"]
    assert clone.facts("groq", "big-one")["reasoning"]["efforts"] == ["low"]


def test_the_price_is_the_one_of_an_ordinary_request(clone):
    clone.write("models/lab/big-one.toml", LAB)
    clone.write(
        "providers/openai/models/big-one.toml",
        """
        base_model = "lab/big-one"
        [cost.text.input]
        price = 2
        cache = { read = 0.1, write = { "30m" = 2.5, "12h" = 5 } }
        [[cost.text.input.overrides]]
        when = { context = { gt = 272_000 } }
        price = 4
        [cost.text.output]
        price = 10
        [[cost.multipliers]]
        when = { batch = { equals = true } }
        factor = { text = 0.5 }
        """,
    )
    clone.write("providers/groq/models/no-price.toml", LAB + "[cost.audio.input]\nprice = 3")
    assert clone.facts("openai", "big-one")["price"] == {"input": 2, "output": 10, "cached": 0.1, "cache_write": 2.5}
    assert "price" not in clone.facts("groq", "no-price")


def test_what_podium_cannot_ask_a_provider_for_is_not_promised(clone):
    """xAI reads PDFs only after an upload, and a search at Groq belongs to other models than those that offer it."""
    for provider in ("openai", "xai", "groq"):
        clone.write(f"providers/{provider}/models/big-one.toml", LAB + "[cost.web_search]\nprice = 10")
    facts = {preset: clone.facts(preset, "big-one") for preset in ("openai", "xai", "groq")}
    assert {preset: facts[preset]["pdfs"] for preset in facts} == {"openai": True, "xai": False, "groq": False}
    assert [preset for preset in facts if "web_search" in facts[preset]] == ["openai", "xai"]


def test_models_that_do_not_chat_say_what_they_are_and_little_more(clone):
    clone.write("providers/openai/models/embed.toml", 'type = "embedding"\n' + LAB + "[cost.text.input]\nprice = 0.02")
    clone.write("providers/openai/models/speak.toml", 'type = "speech"\n' + LAB)
    clone.write("providers/openai/models/paint.toml", 'type = "image"\n' + LAB + "[api.images]")
    clone.write("providers/openai/models/check.toml", LAB + "[api.moderations]")
    assert clone.facts("openai", "embed") == {
        "name": "Big One",
        "kind": "embedding",
        "context": 1_000_000,
        "price": {"input": 0.02, "output": 0},
        "released": "2026-11-17",
    }
    assert clone.facts("openai", "speak") == {"name": "Big One", "kind": "other"}
    assert clone.facts("openai", "paint")["kind"] == "image"
    assert clone.facts("openai", "check") == {"name": "Big One", "kind": "other"}


@pytest.mark.parametrize("line", ['input = ["video"]', 'output = ["audio"]'])
def test_whoever_reads_or_writes_no_text_does_not_chat(clone, line):
    """models.dev has no type for some of them, and then they look like the others."""
    name = line.split()[0]
    lines = [line if one.startswith(f"{name} = [") else one for one in LAB.splitlines()]
    clone.write("providers/nvidia/models/odd.toml", "\n".join(lines))
    assert clone.facts("nvidia", "odd") == {"name": "Big One", "kind": "other"}


@pytest.mark.parametrize(("way", "kind"), [("transcriptions", "transcription"), ("realtime", "other")])
def test_only_what_takes_a_whole_recording_writes_it_down(clone, way, kind):
    clone.write("providers/openai/models/ears.toml", f'type = "transcription"\n{LAB}[api.{way}]\n')
    assert clone.facts("openai", "ears")["kind"] == kind


@pytest.mark.parametrize(
    ("way", "kind"),
    [
        ("[api.images]", "image"),
        ('[api.images]\nbase_url = "https://integrate.api.nvidia.com/v1"', "image"),
        ('[api.images]\nbase_url = "https://ai.api.nvidia.com/v1/genai/big-one"', "other"),
        ("", "other"),
    ],
)
def test_only_a_model_that_draws_where_podium_asks_is_offered_for_pictures(clone, way, kind):
    clone.write("providers/nvidia/models/paint.toml", f'type = "image"\n{LAB}{way}')
    assert clone.facts("nvidia", "paint")["kind"] == kind


@pytest.mark.parametrize(
    ("paid", "price"), [("price = 30", {"input": 5, "output": 30}), ('price = 0.04\nunit = "image"', None)]
)
def test_a_picture_has_a_price_where_it_is_paid_by_the_token(clone, paid, price):
    costs = f"[cost.text.input]\nprice = 5\n[cost.image.output]\n{paid}\n"
    clone.write("providers/openai/models/paint.toml", f'type = "image"\n{LAB}[api.images]\n{costs}')
    assert clone.facts("openai", "paint").get("price") == price


def test_a_model_on_its_way_out_says_so(clone):
    clone.write("providers/xai/models/old.toml", 'status = "deprecated"\n' + LAB)
    clone.write("providers/xai/models/new.toml", 'status = "beta"\n' + LAB)
    assert clone.facts("xai", "old")["note"].endswith(".")
    assert "note" not in clone.facts("xai", "new")


def test_an_update_writes_the_same_bytes_again_and_brings_the_licence(clone, tmp_path, monkeypatch):
    monkeypatch.setattr(update_catalog, "CATALOG", tmp_path / "catalog.json")
    monkeypatch.setattr(update_catalog, "LICENCE", tmp_path / "CATALOG_LICENSE")
    clone.write("providers/xai/models/b.toml", LAB)
    clone.write("providers/xai/models/a.toml", LAB)
    update_catalog.main([str(clone.path)])
    first = (tmp_path / "catalog.json").read_bytes()
    update_catalog.main([str(clone.path)])
    assert (tmp_path / "catalog.json").read_bytes() == first
    assert list(json.loads(first)["xai"]) == ["a", "b"]
    assert "Copyright (c) Somebody" in (tmp_path / "CATALOG_LICENSE").read_text()


def test_a_folder_that_is_not_models_dev_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(update_catalog, "CATALOG", tmp_path / "catalog.json")
    with pytest.raises(SystemExit, match="models.dev"):
        update_catalog.main([str(tmp_path)])
    assert not (tmp_path / "catalog.json").exists()


# ---- the snapshot that ships with Podium ----


def test_the_snapshot_is_small_and_covers_every_provider():
    text = catalog.FILE.read_text(encoding="utf-8")
    assert len(text.encode()) < 400_000
    models = json.loads(text)
    assert set(models) == {preset.id for preset in PRESETS.values() if preset.catalog}
    assert all(models.values())


def test_the_snapshot_holds_only_what_a_model_can_have():
    for preset, models in json.loads(catalog.FILE.read_text(encoding="utf-8")).items():
        for model_id, facts in models.items():
            where = f"{preset} {model_id}"
            model = ModelInfo(id=model_id, **facts)
            assert model.model_dump(exclude_unset=True) == {"id": model_id, **facts}, where
            assert model.name and model.context != 0 and model.max_output != 0, where
            if model.reasoning:
                order = [LEVELS.index(effort) for effort in model.reasoning.efforts]
                assert all(one < other for one, other in pairwise(order)), where
                assert model.reasoning.default in (None, "none", *model.reasoning.efforts), where


def test_every_chat_model_in_the_snapshot_says_how_much_it_reads():
    models = [model for preset in PRESETS for model in known(preset) if model.kind == "chat"]
    assert [model.id for model in models if not model.context] == []


def test_the_licence_of_the_data_is_kept():
    text = catalog.FILE.with_name("CATALOG_LICENSE").read_text(encoding="utf-8")
    assert "MIT License" in text and "Copyright (c) 2025 models.dev" in text and "WITHOUT WARRANTY" in text


# ---- using it ----


@pytest.fixture
def snapshot(monkeypatch):
    """A small one, so that these tests do not change when the real one is updated."""
    price = {"input": 2, "output": 10, "cached": 0.1}
    big = {
        "name": "GPT Big",
        "context": 1_000_000,
        "max_output": 128_000,
        "images": True,
        "pdfs": True,
        "tools": True,
        "reasoning": {"efforts": ["low", "high"]},
        "web_search": True,
        "price": price,
        "released": "2026-11-17",
    }
    data = {
        "openai": {"gpt-big": big, "embed-small": {"name": "Embed", "kind": "embedding"}, "Mixed": {"name": "Mixed"}},
        "anthropic": {
            "opus": {"name": "Opus"},
            "haiku-20250101": {"name": "Haiku of January"},
            "haiku-20251001": {"name": "Haiku of October"},
        },
        "openrouter": {"openai/gpt-big": big | {"name": "Reseller's name"}, "qwen/qwen-8b": {"name": "Qwen 8B"}},
        "huggingface": {"Qwen/Qwen-30B": {"name": "Qwen 30B", "images": False, "context": 40_960, "price": price}},
        "azure": {"gpt-big": big},
    }
    monkeypatch.setattr(catalog, "_catalog", lambda: catalog._Catalog(data))
    return data


def one(preset: str, model: ModelInfo) -> ModelInfo:
    [completed] = complete(preset, [model])
    return completed


def test_a_list_of_bare_ids_gets_names_sizes_and_prices(snapshot):
    models = complete("openai", [ModelInfo(id="gpt-big"), ModelInfo(id="embed-small")])
    assert models[0] == ModelInfo(id="gpt-big", **snapshot["openai"]["gpt-big"])
    assert [model.kind for model in models] == ["chat", "embedding"]


def test_what_the_provider_says_itself_always_wins(snapshot):
    said = ModelInfo(
        id="gpt-big",
        name="Their name",
        kind="chat",
        context=5,
        images=False,
        web_search=False,
        reasoning=Reasoning(efforts=["max"]),
        price=Price(input=0, output=0),
        loaded=False,
    )
    completed = one("openai", said)
    told = said.model_dump(exclude_unset=True)
    assert completed.model_dump(include=told.keys(), exclude_unset=True) == told
    assert (completed.max_output, completed.tools) == (128_000, True)


def test_empty_values_in_a_live_list_count_as_not_said(snapshot):
    empty = ModelInfo(id="gpt-big", name="", context=None, reasoning=Reasoning(), price=None, note="")
    completed = one("openai", empty)
    assert (completed.name, completed.context) == ("GPT Big", 1_000_000)
    assert completed.reasoning.efforts == ["low", "high"]
    assert completed.price.input == 2


def test_a_list_can_say_that_a_model_thinks_and_not_how_that_is_set(snapshot):
    assert one("openai", ModelInfo(id="gpt-big", reasoning=Reasoning())).reasoning.efforts == ["low", "high"]
    assert one("groq", ModelInfo(id="new", reasoning=Reasoning())).reasoning == Reasoning()


@pytest.mark.parametrize(
    ("usual", "said", "default"),
    [
        ("high", Reasoning(efforts=["low", "high"]), "high"),
        ("none", Reasoning(efforts=["low", "high"], can_turn_off=True), "none"),
        ("high", Reasoning(efforts=["low", "high"], default="low"), "low"),
        ("high", Reasoning(efforts=["low", "max"]), None),
        ("none", Reasoning(efforts=["low", "high"]), None),
    ],
    ids=["left open", "off", "said", "a level it does not have", "off where that is not possible"],
)
def test_only_the_usual_level_is_added_to_the_levels_of_a_list(snapshot, usual, said, default):
    snapshot["openai"]["gpt-big"]["reasoning"] = {"efforts": ["low", "high"], "default": usual, "can_turn_off": True}
    completed = one("openai", ModelInfo(id="gpt-big", reasoning=said)).reasoning
    assert completed == said.model_copy(update={"default": default})


def test_a_model_without_levels_gets_none_from_the_catalog(snapshot):
    """Adapters go by that: such a model wants to be told how long to think in another way."""
    only_on_and_off = Reasoning(default="none", can_turn_off=True)
    assert one("openai", ModelInfo(id="gpt-big", reasoning=only_on_and_off)).reasoning == only_on_and_off


def test_a_price_is_never_put_together_from_two_sources(snapshot):
    assert one("openai", ModelInfo(id="gpt-big", price=Price(input=1, output=1))).price.cached is None


@pytest.mark.parametrize(
    ("live_id", "name"),
    [
        ("gpt-big-2026-11-17", "GPT Big (2026-11-17)"),
        ("gpt-big-20261117", "GPT Big (2026-11-17)"),
        ("models/gpt-big", "GPT Big"),
        ("GPT-BIG", "GPT Big"),
        ("mixed", "Mixed"),
    ],
)
def test_ids_are_matched_the_way_providers_write_them(snapshot, live_id, name):
    completed = one("openai", ModelInfo(id=live_id))
    assert (completed.id, completed.name) == (live_id, name)


def test_an_id_without_a_date_means_the_newest_one(snapshot):
    assert one("anthropic", ModelInfo(id="haiku")).name == "Haiku of October"
    assert one("anthropic", ModelInfo(id="haiku-20250101")).name == "Haiku of January"


@pytest.mark.parametrize("live_id", ["gpt-big-mini", "gpt-bi", "big", "gpt-big:free", "gpt", "", "models/"])
def test_a_similar_id_is_another_model(snapshot, live_id):
    assert one("openai", ModelInfo(id=live_id)) == ModelInfo(id=live_id, name=live_id)


@pytest.mark.parametrize("preset", ["vllm", "litellm", "custom", "groq", "a preset from the future"])
def test_elsewhere_a_known_model_keeps_what_does_not_depend_on_the_place(snapshot, preset):
    completed = one(preset, ModelInfo(id="Qwen/Qwen-30B", context=8_192))
    assert completed == ModelInfo(id="Qwen/Qwen-30B", name="Qwen 30B", images=False, context=8_192)
    through_a_gateway = one(preset, ModelInfo(id="openai/gpt-big"))
    assert through_a_gateway.name == "GPT Big", "its maker knows it better than a reseller"
    assert through_a_gateway.tools and through_a_gateway.reasoning.efforts == ["low", "high"]
    assert (through_a_gateway.context, through_a_gateway.price, through_a_gateway.pdfs) == (None, None, None)
    assert not through_a_gateway.web_search


def test_known_lists_the_models_of_a_provider_that_gives_no_list(snapshot):
    assert [model.id for model in known("openai")] == ["gpt-big", "embed-small", "Mixed"]
    assert known("openai")[0].price == Price(input=2, output=10, cached=0.1)


@pytest.mark.parametrize("preset", ["custom", "ollama", "vllm", "a preset from the future"])
def test_nothing_is_known_where_the_person_decides_what_runs(snapshot, preset):
    assert known(preset) == []


def test_the_models_on_azure_have_the_names_that_the_person_gave_them(snapshot):
    assert known("azure") == []
    assert one("azure", ModelInfo(id="gpt-big")).context == 1_000_000


def test_the_real_snapshot_knows_the_models_people_start_with():
    [sol, embedding] = complete("openai", [ModelInfo(id="gpt-6.2-sol"), ModelInfo(id="text-embedding-3-small")])
    assert sol.context == 1_050_000 and sol.reasoning.efforts and sol.price.output > sol.price.input > 0
    assert embedding.kind == "embedding"
