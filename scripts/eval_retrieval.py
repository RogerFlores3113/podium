"""Shows how good the search over files is, on the small set in tests/eval.

    python -m scripts.eval_retrieval             the numbers, from the frozen vectors: no key, no network
    python -m scripts.eval_retrieval --freeze    makes the vectors again, after the set has changed

Only --freeze asks a model, with the key in OPENAI_API_KEY. The numbers that the test holds the search to
stay as they are: change "baseline" by hand when a new set needs others.
"""

import argparse
import asyncio
import json
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2

from app.db import Database
from app.eval.dataset import load_corpus, load_frozen, load_golden
from app.eval.retrieval_eval import evaluate, frozen_embedder, store
from app.schema import prepare

SET = Path(__file__).resolve().parent.parent / "tests" / "eval"
FROZEN = SET / "frozen_vectors.json"
MODEL = "text-embedding-3-small"
ADDRESS = "https://api.openai.com/v1/embeddings"


@asynccontextmanager
async def empty_database() -> AsyncIterator[Database]:
    with tempfile.TemporaryDirectory(prefix="podium-eval-") as folder:
        db = Database(f"sqlite+aiosqlite:///{Path(folder) / 'eval.db'}")
        try:
            await prepare(db)
            yield db
        finally:
            await db.close()


async def scores_of(frozen: dict) -> dict[str, dict[str, float]]:
    """The scores of the search as it is, and of its words alone."""
    corpus, golden = load_corpus(SET / "corpus.json"), load_golden(SET / "golden.json")
    embedder = frozen_embedder(frozen, corpus)
    async with empty_database() as db:
        names = await store(db, corpus, embedder)
        return {
            "words and meaning": await evaluate(db, names, golden, embedder),
            "words alone": await evaluate(db, names, golden, None),
        }


def ask_model(texts: list[str], key: str) -> list[list[float]]:
    headers = {"Authorization": f"Bearer {key}"}
    answer = httpx2.post(ADDRESS, headers=headers, json={"model": MODEL, "input": texts}, timeout=60)
    answer.raise_for_status()
    return [row["embedding"] for row in sorted(answer.json()["data"], key=lambda row: row["index"])]


def make_vectors(key: str) -> dict:
    corpus = load_corpus(SET / "corpus.json")
    questions = [case.query for case in load_golden(SET / "golden.json")]
    vectors = ask_model([*corpus.values(), *questions], key)
    return {
        "embedding_model": MODEL,
        "dimensions": len(vectors[0]),
        "synthetic": False,
        "corpus": dict(zip(corpus, vectors, strict=False)),
        "queries": dict(zip(questions, vectors[len(corpus) :], strict=True)),
        "baseline": load_frozen(FROZEN)["baseline"],
    }


def show(scores: dict[str, dict[str, float]]) -> None:
    for search, numbers in scores.items():
        print(f"{search:<18}", "  ".join(f"{name} {value:.4f}" for name, value in numbers.items()))


def main() -> None:
    parser = argparse.ArgumentParser(description="Shows how good the search over files is.")
    parser.add_argument("--freeze", action="store_true", help="make the vectors again, with OPENAI_API_KEY")
    if parser.parse_args().freeze:
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise SystemExit("Set OPENAI_API_KEY first.")
        FROZEN.write_text(json.dumps(make_vectors(key), indent=2) + "\n", encoding="utf-8")
    frozen = load_frozen(FROZEN)
    show(asyncio.run(scores_of(frozen)) | {"to reach": frozen["baseline"]})


if __name__ == "__main__":
    main()
