"""Makes app/providers/catalog.json from models.dev: what models can do and cost, where a provider does not say.

    uv run python -m scripts.update_catalog [folder with a clone of https://github.com/sst/models.dev]

Without a folder it fetches the newest version by itself, which needs git. Afterwards run
tests/providers/test_catalog.py: it notices when the format of models.dev has changed.
"""

import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from app.providers.presets import PRESETS, Preset

SOURCE = "https://github.com/sst/models.dev"
CATALOG = Path(__file__).parents[1] / "app/providers/catalog.json"
LICENCE = CATALOG.with_name("CATALOG_LICENSE")

# What models.dev calls the API that Podium's adapter for a protocol talks to.
API = {
    "openai-chat": "chat-completions",
    "openai-responses": "responses",
    "anthropic": "messages",
    "gemini": "interactions",
    "ollama": "chat-completions",
}
# A model may be able to do more than Podium's adapter can ask its provider for.
SEARCHES = {"openai", "anthropic", "google", "xai", "azure", "perplexity"}
TAKES_PDFS = {"openai", "anthropic", "google", "openrouter", "mistral", "azure", "zai"}  # xAI only after an upload
RETIRING = "The provider is going to switch this model off."
NOT_LEVELS = ("none", "default", "disabled")  # words for no thinking, or for the model's own choice


def main(arguments: list[str]) -> None:
    if arguments:
        update(Path(arguments[0]))
        return
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["git", "clone", "--quiet", "--depth=1", SOURCE, folder], check=True)
        update(Path(folder))


def update(clone: Path) -> None:
    licence = clone / "LICENSE"
    if not (clone / "providers").is_dir() or not licence.is_file():
        raise SystemExit(f"{clone} is not a clone of {SOURCE}, a copy of models.dev.")
    CATALOG.write_text(as_text(catalog_from(clone)), encoding="utf-8")
    note = f"catalog.json is made from {SOURCE}, which comes with this licence:\n\n"
    LICENCE.write_text(note + licence.read_text(encoding="utf-8"), encoding="utf-8")


def as_text(catalog: dict[str, dict[str, dict]]) -> str:
    """One model per line and always in the same order, so that a new version shows what changed."""
    sections = []
    for preset, models in catalog.items():
        lines = [f"{_compact(model_id)}:{_compact(facts)}" for model_id, facts in models.items()]
        sections.append(f"{_compact(preset)}:{{\n" + ",\n".join(lines) + "\n}")
    return "{\n" + ",\n".join(sections) + "\n}\n"


def _compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ---- reading models.dev ----


def catalog_from(clone: Path) -> dict[str, dict[str, dict]]:
    """For every preset with a catalog: its models by id, with the fields of ModelInfo that are known."""
    with_catalog = sorted((preset for preset in PRESETS.values() if preset.catalog), key=lambda preset: preset.id)
    return {preset.id: _models_of(clone, preset) for preset in with_catalog}


def _models_of(clone: Path, preset: Preset) -> dict[str, dict]:
    """A model's id is the path of its file, because some ids have slashes in them."""
    folder = clone / "providers" / preset.catalog / "models"
    ids = sorted(file.relative_to(folder).as_posix().removesuffix(".toml") for file in folder.rglob("*.toml"))
    models = {model_id: _read(clone, folder / f"{model_id}.toml") for model_id in ids}
    return {model_id: facts_of(model, preset) for model_id, model in models.items() if not model.get("v1_only")}


def _read(clone: Path, file: Path) -> dict:
    """A model at one provider. What its file does not say stands in the description by its maker."""
    model = tomllib.loads(file.read_text(encoding="utf-8"))
    if "base_model" not in model:
        return model
    maker = tomllib.loads((clone / "models" / f"{model['base_model']}.toml").read_text(encoding="utf-8"))
    merged = _merge(maker, model)
    for path in model.get("base_model_omit", []):
        *tables, last = path.split(".")
        table = merged
        for name in tables:
            table = table.get(name, {})
        table.pop(last, None)
    return merged


def _merge(under: dict, over: dict) -> dict:
    """Tables are merged. Everything else is replaced, lists too."""
    merged = under | over
    for name in under.keys() & over.keys():
        if isinstance(under[name], dict) and isinstance(over[name], dict):
            merged[name] = _merge(under[name], over[name])
    return merged


# ---- the facts Podium keeps ----


def facts_of(model: dict, preset: Preset) -> dict:
    """Fields of ModelInfo. What nobody said is left out."""
    kind = _kind(model, preset)
    facts = {"name": model["name"]}
    if kind != "chat":
        facts["kind"] = kind
    if kind == "other":  # never offered, so more would only take space
        return facts
    limits, abilities, reads = model["limit"], model.get("capabilities", {}), model["modalities"]["input"]
    facts["context"] = limits.get("context") or None
    if kind == "chat":
        facts |= {
            "max_output": limits.get("output") or None,
            "images": any(mime.startswith("image") for mime in reads),
            "pdfs": "application/pdf" in reads and preset.id in TAKES_PDFS,
            "tools": abilities.get("tools", {}).get("supported"),
            "reasoning": _reasoning(model, API[preset.protocol]),
            "web_search": True if "web_search" in model.get("cost", {}) and preset.id in SEARCHES else None,
        }
    facts |= {
        "price": _price(model, kind),
        "released": model.get("release_date"),
        "note": RETIRING if model.get("status") == "deprecated" else None,
    }
    return {name: value for name, value in facts.items() if value is not None}


def _kind(model: dict, preset: Preset) -> str:
    kind = model.get("type", "chat")
    if kind not in ("chat", "embedding", "image", "transcription"):
        return "other"
    if kind == "transcription" and not set(model.get("api", {})) & {"transcriptions", "interactions"}:
        return "other"  # it only listens to a conversation while it goes on
    if kind == "image" and not _draws_at(model, preset.base_url):
        return "other"
    if kind == "chat" and not all("text" in model["modalities"][way] for way in ("input", "output")):
        return "other"  # it cleans up a recording or looks at videos, and models.dev has no type for that
    # `api` lists every way to call a model. On Azure it is the person who chooses the protocol.
    other_way = "api" in model and API[preset.protocol] not in model["api"] and preset.base_url
    return "other" if kind == "chat" and other_way else kind


def _draws_at(model: dict, base_url: str) -> bool:
    """Whether pictures are asked for like everything else. Some models have an address and a form of their own."""
    images = model.get("api", {}).get("images")
    return images is not None and images.get("base_url", base_url) == base_url


def _reasoning(model: dict, api: str) -> dict | None:
    """How thinking is set. An API that differs from the others describes it once more for itself."""
    for abilities in (model.get("api", {}).get(api, {}).get("capabilities", {}), model.get("capabilities", {})):
        if "reasoning" in abilities:
            return _controls(abilities["reasoning"])
    return None


def _controls(reasoning: dict) -> dict | None:
    if not reasoning["supported"]:
        return None
    levels, default = reasoning.get("effort", []), reasoning.get("default", {}).get("value")
    controls = {
        "efforts": [level for level in levels if level not in NOT_LEVELS],
        "default": {False: "none", True: None}.get(default, default),
        "can_turn_off": "none" in levels or reasoning.get("toggle", False),
    }
    return {name: value for name, value in controls.items() if value}


def _price(model: dict, kind: str) -> dict | None:
    """Dollars for an ordinary request. Long contexts, batches and rush hours can cost more or less."""
    costs = model.get("cost", {})
    read, written = costs.get("text", {}).get("input", {}), costs.get("text", {}).get("output", {})
    if kind == "image":  # what it puts out are pictures, and few of them are paid by the token
        pictures = costs.get("image", {}).get("output", {})
        written = {} if "unit" in pictures else pictures
    if "price" not in read or ("price" not in written and kind != "embedding"):
        return None
    cache = read.get("cache", {})
    keep = cache.get("write")
    price = {
        "input": read["price"],
        "output": written.get("price", 0),
        "cached": cache.get("read"),
        "cache_write": next(iter(keep.values())) if isinstance(keep, dict) else keep,  # the shortest time first
    }
    return {name: value for name, value in price.items() if value is not None}


if __name__ == "__main__":
    main(sys.argv[1:])
