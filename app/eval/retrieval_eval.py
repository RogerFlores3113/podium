"""Asks the real search every question of the set, and scores what it finds.

The vectors come out of a file, so the numbers are the same every time and need no key and no server. A change that
makes the search worse shows as a number below the ones that were frozen together with the vectors.
"""

import uuid
from statistics import mean

from app.db import Database
from app.eval.dataset import EvalCase
from app.eval.metrics import hit_rate_at_k, reciprocal_rank
from app.models import Chunk, File, User
from app.services import retrieval
from app.services.embeddings import Embedder

READER = "eval"  # who asks


def frozen_embedder(frozen: dict, corpus: dict[str, str]) -> Embedder:
    """Answers with the vectors of the file, as if the model had just made them."""
    vectors = {corpus[name]: vector for name, vector in frozen["corpus"].items()} | frozen["queries"]

    async def ask(texts: list[str]) -> list[list[float]]:
        return [vectors[text] for text in texts]

    return Embedder(frozen["embedding_model"], ask)


async def store(db: Database, corpus: dict[str, str], embedder: Embedder) -> dict[uuid.UUID, str]:
    """Puts every passage into a file of its own that is named like its id. Returns the names by file."""
    vectors = await embedder(list(corpus.values()))
    names = {uuid.uuid4(): name for name in corpus}
    async with db.write() as session:
        session.add(User(clerk_id=READER))
        await session.flush()
        for file_id, name in names.items():
            session.add(File(id=file_id, user_id=READER, name=name, storage_path=name, status="ready"))
        await session.flush()
        for file_id, text, vector in zip(names, corpus.values(), vectors, strict=True):
            made = {"embedding": vector, "embedding_model": embedder.name}
            session.add(Chunk(file_id=file_id, user_id=READER, content=text, chunk_index=0, **made))
    return names


async def rank(db: Database, names: dict[uuid.UUID, str], question: str, embedder: Embedder | None) -> list[str]:
    """The ids of the passages the search finds, best first. Without an embedder it only goes by words."""
    passages, _ = await retrieval.find(db, READER, question, names, embedder, limit=len(names))
    return [passage.file_name for passage in passages]


async def evaluate(
    db: Database, names: dict[uuid.UUID, str], golden: list[EvalCase], embedder: Embedder | None
) -> dict[str, float]:
    rankings = [(await rank(db, names, case.query, embedder), case.relevant_ids) for case in golden]
    return {
        "hit_rate_at_3": mean(hit_rate_at_k(ranked, relevant, 3) for ranked, relevant in rankings),
        "hit_rate_at_5": mean(hit_rate_at_k(ranked, relevant, 5) for ranked, relevant in rankings),
        "mrr": mean(reciprocal_rank(ranked, relevant) for ranked, relevant in rankings),
    }
