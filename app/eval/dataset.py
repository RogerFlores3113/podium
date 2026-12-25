"""The set: passages, and questions with the passages a person thought should answer them."""

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class EvalCase:
    query: str
    relevant_ids: set[str]


def load_corpus(path: Path) -> dict[str, str]:
    """The texts of the passages by id."""
    return {passage["id"]: passage["text"] for passage in _read(path)}


def load_golden(path: Path) -> list[EvalCase]:
    return [EvalCase(case["query"], set(case["relevant_ids"])) for case in _read(path)]


def load_frozen(path: Path) -> dict:
    """The vectors of all passages and questions, made once by a real model, and how good the search was then."""
    return _read(path)


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))
