"""What is known about models whose provider does not say: names, sizes, abilities, prices.

`catalog.json` comes from models.dev through scripts/update_catalog.py and ships with Podium, so nobody has
to be asked. It is read on first use. It only fills gaps, because a provider knows its own models best.
"""

import json
import re
from functools import cache
from pathlib import Path

from app.providers.base import ModelInfo
from app.providers.presets import PRESETS

FILE = Path(__file__).with_name("catalog.json")

# True of a model wherever it runs. The rest depends on who runs it, and how.
ANYWHERE = ("name", "kind", "images", "tools", "reasoning", "released")

_DATE = re.compile(r"[-@](20\d\d)-?(\d\d)-?(\d\d)$")  # gpt-4o-2024-08-06, claude-haiku-4-5-20251001


def complete(preset: str, models: list[ModelInfo]) -> list[ModelInfo]:
    """The same models, with what the provider's own list left open. What it did say is not touched."""
    return [_filled(model, _catalog().facts(preset, model.id)) for model in models]


def known(preset: str) -> list[ModelInfo]:
    """The models of a provider that gives no list. Empty where the person decides what runs, or what it is called."""
    if preset not in PRESETS or not PRESETS[preset].base_url:
        return []
    return [ModelInfo(id=model_id, **facts) for model_id, facts in _catalog().models.get(preset, {}).items()]


def _filled(model: ModelInfo, facts: dict) -> ModelInfo:
    dumped = model.model_dump(exclude_unset=True, exclude_none=True)
    said = {name: value for name, value in dumped.items() if value != ""}
    if "reasoning" in said:
        said["reasoning"] = _controls(said["reasoning"], facts.get("reasoning", {}))
    return ModelInfo(**{"id": model.id, "name": model.id} | facts | said)


def _controls(said: dict, known: dict) -> dict:
    """How thinking is set. A list can say only that a model thinks, or leave out which level is the usual one."""
    if not said:
        return known
    levels = said.get("efforts", []) + (["none"] if said.get("can_turn_off") else [])
    return {"default": known["default"]} | said if known.get("default") in levels else said


class _Catalog:
    """The models in the file by preset, and two ways to find one: at its provider, or anywhere."""

    def __init__(self, models: dict[str, dict[str, dict]]):
        self.models = models
        self._own = {preset: _by_name(section) for preset, section in models.items()}
        # Who made a model describes it better than those who only run it. Makers come last here, so they win.
        makers_last = sorted(models, key=lambda preset: bool(PRESETS[preset].first_model))
        self._anywhere = {_last_part(name): facts for one in makers_last for name, facts in self._own[one].items()}

    def facts(self, preset: str, model_id: str) -> dict:
        name = model_id.lower().removeprefix("models/")
        if own := _look_up(self._own.get(preset, {}), name):
            return own
        elsewhere = _look_up(self._anywhere, _last_part(name))
        return {field: value for field, value in elsewhere.items() if field in ANYWHERE}


@cache
def _catalog() -> _Catalog:
    return _Catalog(json.loads(FILE.read_text(encoding="utf-8")))


def _by_name(models: dict[str, dict]) -> dict[str, dict]:
    """By id in lower case. An id without its date means the newest one, unless the catalog has it like that."""
    exact = {model_id.lower(): facts for model_id, facts in models.items()}
    return {_DATE.sub("", name): exact[name] for name in sorted(exact)} | exact


def _look_up(models: dict[str, dict], name: str) -> dict:
    """An id with a date is a frozen copy of a model. When only the model is known, that describes it too."""
    if name in models:
        return models[name]
    date = _DATE.search(name)
    facts = models.get(name[: date.start()]) if date else None
    return facts | {"name": f"{facts['name']} ({'-'.join(date.groups())})"} if facts else {}


def _last_part(name: str) -> str:
    """Without who made it, which every host writes in its own way: Qwen/, qwen/, accounts/fireworks/models/."""
    return name.rpartition("/")[2]
