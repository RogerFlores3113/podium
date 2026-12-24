"""Vectors: numbers for the meaning of a text, so that a search also finds what is said in other words.

Every vector is stored next to the name of the model that made it. Those of two models have nothing to
do with each other, so after another model was chosen all of them are made again, in the background.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable, Iterable
from functools import partial
from typing import TYPE_CHECKING

from sqlalchemy import bindparam, select, update

from app.auth import Identity
from app.errors import Problem
from app.models import Chunk
from app.providers import adapter_for
from app.providers.base import ProviderError
from app.runtime import Runtime
from app.services import connections, user_settings

if TYPE_CHECKING:
    import numpy  # takes a tenth of a second to load, so it waits until somebody searches

logger = logging.getLogger(__name__)

BATCH = 100  # texts in one request, the most Gemini takes
LONGEST = 8_000  # characters of one text. The models read 8,192 tokens at most, and rarely need them.

_at_work: set[uuid.UUID] = set()  # files whose vectors are being made right now


class Embedder:
    """The embedding model a person chose. Call it with texts to get their vectors."""

    def __init__(self, name: str, ask: Callable[[list[str]], Awaitable[list[list[float]]]]):
        self.name = name[:200]  # as much as the column holds
        self._ask = ask

    async def __call__(self, texts: list[str]) -> list[bytes]:
        """One vector for each text: numbers of four bytes, with length 1. Raises ProviderError."""
        vectors = []
        for start in range(0, len(texts), BATCH):
            batch = [text[:LONGEST] for text in texts[start : start + BATCH]]
            answer = await self._ask(batch)
            vectors += await asyncio.to_thread(_normalised, answer, len(batch))
        return vectors


async def embedder_for(runtime: Runtime, me: Identity) -> Embedder | None:
    """None when the person chose no model, or when it cannot be used now. Then words have to do."""
    async with runtime.db.read() as session:
        chosen = (await user_settings.load(session, me.user_id)).embedding_model
        if chosen is None:
            return None
        try:
            connection = await connections.get_connection(session, me.user_id, chosen.connection_id)
        except Problem:
            return None
    if not connection.enabled:
        return None
    try:
        target = await asyncio.to_thread(connections.target_for, connection)
    except Problem:
        return None
    ask = partial(adapter_for(target.protocol).embed, runtime.http, target, chosen.model_id)
    return Embedder(f"{target.preset}/{chosen.model_id}", ask)


def similarities(question: bytes, stored: list[bytes]) -> "numpy.ndarray":
    """How close the stored vectors are to the question, from -1 to 1. One of another length counts as 0."""
    import numpy

    found = numpy.zeros(len(stored), "f4")
    comparable = [index for index, vector in enumerate(stored) if len(vector) == len(question)]
    matrix = numpy.frombuffer(b"".join(stored[index] for index in comparable), "<f4")
    found[comparable] = matrix.reshape(len(comparable), -1) @ numpy.frombuffer(question, "<f4") if comparable else 0
    return found


async def complete(runtime: Runtime, me: Identity, file_ids: Iterable[uuid.UUID]) -> None:
    """Makes the vectors that passages of these files lack. When the model fails, words still find them and the
    next search tries again."""
    mine = set(file_ids) - _at_work
    _at_work.update(mine)
    try:
        for file_id in mine:
            if embedder := await embedder_for(runtime, me):
                await _complete_file(runtime, me, file_id, embedder)
    except ProviderError as error:
        logger.warning("%s made no vectors: %s %s", embedder.name, error.message, error.detail)
    finally:
        _at_work.difference_update(mine)


async def _complete_file(runtime: Runtime, me: Identity, file_id: uuid.UUID, embedder: Embedder) -> None:
    lacking = (
        select(Chunk.id, Chunk.content)
        .where(Chunk.file_id == file_id, Chunk.user_id == me.user_id)
        .where(Chunk.embedding_model.is_distinct_from(embedder.name))
        .order_by(Chunk.id)
        .limit(BATCH)
    )
    chunks = Chunk.__table__
    store = (
        update(chunks)
        .where(chunks.c.id == bindparam("passage"))
        .values(embedding=bindparam("vector"), embedding_model=embedder.name)
    )
    while True:
        async with runtime.db.read() as session:
            passages = (await session.execute(lacking)).all()
        if not passages:
            return
        vectors = await embedder([passage.content for passage in passages])
        rows = [{"passage": row.id, "vector": vector} for row, vector in zip(passages, vectors, strict=True)]
        async with runtime.db.write() as session:
            await session.execute(store, rows)


def _normalised(vectors: list[list[float]], count: int) -> list[bytes]:
    """With length 1 the similarity of two vectors is a simple product."""
    import numpy

    try:
        matrix = numpy.asarray(vectors, "<f4")
    except (TypeError, ValueError):
        matrix = numpy.empty(0)
    if matrix.ndim != 2 or len(matrix) != count or not matrix.size or not numpy.isfinite(matrix).all():
        message = (
            "The embedding model did not answer with one vector for each text. Choose another one in the settings."
        )
        raise ProviderError("bad_response", message)
    lengths = numpy.linalg.norm(matrix, axis=1, keepdims=True)
    return [row.tobytes() for row in matrix / numpy.where(lengths == 0, 1, lengths)]
