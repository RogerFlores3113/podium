"""Finds the passages that answer a question: always by their words, and by their meaning where the person chose
an embedding model. Each way gives a ranking, and a passage high up in both comes first."""

import asyncio
import json
import logging
import re
import sqlite3
import uuid
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import ARRAY, Uuid, any_, case, literal, select
from sqlalchemy.engine import make_url

from app.auth import Identity
from app.db import Database
from app.models import Chunk, File
from app.providers.base import ProviderError
from app.runtime import Runtime
from app.search import find_chunks
from app.services import embeddings
from app.services.embeddings import Embedder

if TYPE_CHECKING:
    import numpy

logger = logging.getLogger(__name__)

PATIENCE = 20  # seconds for the vector of the question. After that only its words count
DEPTH = 100  # places of each ranking that count
IDS_AT_ONCE = 10_000  # neither database takes more than 32,766 values with one question
MANY = 10_000  # passages looked up by their words, before those of other files are left out
FLATNESS = 60  # of the usual formula for joining rankings. The higher, the less the very first places stand out
SLAB = 50  # vectors compared at once: they still fit into the processor's own memory
# Words that stand in nearly every English text. They say nothing about a passage, yet Postgres counts them like any
# other word, and ranking everything that contains them takes long.
COMMON = frozenset(
    "a about all an and any are as at be by can could did do does for from had has have how i if in into is it its me "
    "my no not of on or our should so that the their them there these they this those to was we were what when where "
    "which who why will with would you your".split()
)


@dataclass(frozen=True, slots=True)
class Passage:
    file_id: uuid.UUID
    file_name: str
    page: int | None
    text: str
    score: float


async def search(
    runtime: Runtime, me: Identity, question: str, file_ids: list[uuid.UUID] | None, limit: int = 8
) -> list[Passage]:
    """The best passages first. Without file ids, all of the person's library is searched."""
    names = await _names(runtime.db, me.user_id, file_ids)
    if not names or not question.strip():
        return []
    embedder = await embeddings.embedder_for(runtime, me)
    passages, lacking = await find(runtime.db, me.user_id, question, names, embedder, limit)
    if lacking:
        runtime.jobs.soon(embeddings.complete(runtime, me, lacking))
    return passages


async def find(
    db: Database, user_id: str, question: str, names: dict[uuid.UUID, str], embedder: Embedder | None, limit: int
) -> tuple[list[Passage], set[uuid.UUID]]:
    """The search in the files with these names, and which of them have passages without a vector of this model."""
    async with db.read() as session:
        hits = await find_chunks(session, user_id, _telling(question), MANY)
    by_words = [hit.chunk_id for hit in hits if hit.file_id in names]
    by_meaning, lacking = await _rank_by_meaning(db, question, list(names), embedder)
    scores = fuse(by_words[:DEPTH], by_meaning)
    return await _best(db, scores, names, limit), lacking


def _telling(question: str) -> str:
    words = [word for word in re.findall(r"\w+", question) if word.casefold() not in COMMON]
    return " ".join(words) or question


def fuse(*rankings: list[int]) -> dict[int, float]:
    """Reciprocal rank fusion: only places count, because the scores of two searches cannot be compared."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for place, passage in enumerate(ranking, 1):
            scores[passage] = scores.get(passage, 0) + 1 / (FLATNESS + place)
    return dict(sorted(scores.items(), key=lambda item: item[1], reverse=True))


async def _names(db: Database, user_id: str, file_ids: list[uuid.UUID] | None) -> dict[uuid.UUID, str]:
    if file_ids is None:
        wanted = [File.conversation_id.is_(None) & File.project_id.is_(None)]
    else:
        wanted = [File.id.in_(some) for some in batched(file_ids, IDS_AT_ONCE, strict=False)]
    query = select(File.id, File.name).where(File.user_id == user_id, File.status == "ready")
    async with db.read() as session:
        return {file.id: file.name for which in wanted for file in await session.execute(query.where(which))}


async def _best(db: Database, scores: dict[int, float], names: dict[uuid.UUID, str], limit: int) -> list[Passage]:
    """The first places with their texts. People have the same file twice, in a chat and in the library."""
    columns = Chunk.id, Chunk.file_id, Chunk.page, Chunk.content
    async with db.read() as session:
        rows = {row.id: row for row in await session.execute(select(*columns).where(Chunk.id.in_(scores)))}
    different: dict[str, Passage] = {}
    for passage, score in scores.items():
        if row := rows.get(passage):
            found = Passage(row.file_id, names[row.file_id], row.page, row.content, score)
            different.setdefault(row.content, found)
    return list(different.values())[:limit]


# ---- by meaning ----


async def _rank_by_meaning(
    db: Database, question: str, file_ids: list[uuid.UUID], embedder: Embedder | None
) -> tuple[list[int], set[uuid.UUID]]:
    if embedder is None:
        return [], set()
    try:
        async with asyncio.timeout(PATIENCE):
            [vector] = await embedder([question])
    except (ProviderError, TimeoutError) as error:
        logger.warning("Searching by words only, because %s did not answer: %s", embedder.name, error)
        return [], set()
    if db.is_sqlite:
        comparison = await asyncio.to_thread(_compare_in_sqlite, db.url, embedder.name, vector, file_ids)
    else:
        comparison = await _compare_in_postgres(db, embedder.name, vector, file_ids)
    return comparison.nearest(DEPTH), comparison.lacking


class _Comparison:
    """Compares a few passages at a time and forgets their vectors at once. All of them together would take
    hundreds of megabytes, and reading them again takes less than a tenth of a second for 20,000."""

    def __init__(self, question: bytes):
        self._question = question
        self._passages: list[int] = []
        self._scores: list[numpy.ndarray] = []
        self.lacking: set[uuid.UUID] = set()  # files with passages that could not be compared

    def add(self, rows: Sequence[tuple[int, uuid.UUID | str, bytes | None]]) -> None:
        """Rows of passage, file and vector. Without a vector of the right model it is None."""
        missing = {file for _, file, vector in rows if vector is None}
        self.lacking |= {uuid.UUID(file) if isinstance(file, str) else file for file in missing}
        # Two servers can call different models by one name. Their vectors have another length and mean nothing here.
        alike = [(passage, vector) for passage, _, vector in rows if vector and len(vector) == len(self._question)]
        self._passages += [passage for passage, _ in alike]
        self._scores.append(embeddings.similarities(self._question, [vector for _, vector in alike]))

    def nearest(self, count: int) -> list[int]:
        import numpy

        if not self._passages:
            return []
        order = numpy.argsort(-numpy.concatenate(self._scores), kind="stable")
        return [self._passages[place] for place in order[:count]]


def _compare_in_sqlite(url: str, model: str, question: bytes, file_ids: list[uuid.UUID]) -> _Comparison:
    """With a connection of its own, straight from the file into the comparison: three times as fast as handing
    every row from thread to thread through the shared ones."""
    comparison = _Comparison(question)
    path = Path(make_url(url).database).resolve().as_uri()
    rows = """
        SELECT id, file_id, CASE WHEN embedding_model = ? THEN embedding END FROM chunks
        WHERE file_id IN (SELECT value FROM json_each(?))
    """
    with closing(sqlite3.connect(f"{path}?mode=ro", uri=True)) as connection:
        found = connection.execute(rows, (model, json.dumps([file_id.hex for file_id in file_ids])))
        while slab := found.fetchmany(SLAB):
            comparison.add(slab)
    return comparison


async def _compare_in_postgres(db: Database, model: str, question: bytes, file_ids: list[uuid.UUID]) -> _Comparison:
    comparison = _Comparison(question)
    vector = case((Chunk.embedding_model == model, Chunk.embedding))
    searched = any_(literal(file_ids, ARRAY(Uuid)))  # one value, however many there are
    rows = select(Chunk.id, Chunk.file_id, vector).where(Chunk.file_id == searched)
    async with db.read() as session:
        async for slab in (await session.stream(rows)).partitions(500):
            comparison.add(slab)
    return comparison
