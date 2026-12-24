"""What Podium remembers about a person."""

import asyncio
import logging
import re
import uuid
from itertools import accumulate
from typing import Literal, get_args

from sqlalchemy import Select, case, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.db import now
from app.errors import Problem, invalid, not_found
from app.models import Memory, User
from app.providers.base import ProviderError
from app.runs.parts import storable
from app.runtime import Runtime

logger = logging.getLogger(__name__)

Category = Literal["fact", "preference", "context"]

ALWAYS_TOLD = 40  # the rest is found with the search_memories tool
TOLD_TOGETHER = 8_000  # characters of them, since a small local model has no room for forty long ones
LONGEST = 1_000  # characters
NEARLY_THE_SAME = 0.85  # of the words of the longer one
MOST_WAITING = 100  # from other apps, so that none of them can fill the list
EMBEDDING_SECONDS = 20
VECTORS_AT_ONCE = 200

_WORD = re.compile(r"\w+[+#]*")  # C, C++ and C# are three different things to like
_ARTICLES = {"a", "an", "the"}


async def always_told(session: AsyncSession, user_id: str) -> list[str]:
    """The memories every chat starts with: facts and preferences before passing context, newest first."""
    lasting_first = case((Memory.category == "context", 1), else_=0)
    query = (
        select(Memory.content)
        .where(Memory.user_id == user_id, Memory.is_active)
        .order_by(lasting_first, Memory.updated_at.desc())
        .limit(ALWAYS_TOLD)
    )
    newest = list(await session.scalars(query))
    lengths = accumulate(map(len, newest))
    return newest[: sum(length <= TOLD_TOGETHER for length in lengths)]


def is_waiting(memory: Memory) -> bool:
    """It came from outside, and no model is told before the person accepts it."""
    return not memory.is_active and bool((memory.extra or {}).get("waiting"))


def origin_of(memory: Memory) -> str:
    """The app it came from. Empty when it is Podium's own."""
    return (memory.extra or {}).get("from", "")


# ---- for the person ----


async def listed(session: AsyncSession, user_id: str, typed: str = "") -> list[Memory]:
    """What is remembered and what waits, newest first. With words: those that contain every one."""
    wanted = typed.casefold().split()
    rows = await session.scalars(_known(user_id))
    return [memory for memory in rows if all(word in memory.content.casefold() for word in wanted)]


async def get_memory(session: AsyncSession, user_id: str, memory_id: uuid.UUID) -> Memory:
    memory = await session.get(Memory, memory_id)
    if memory is None or memory.user_id != user_id or not (memory.is_active or is_waiting(memory)):
        raise not_found("memory")
    return memory


async def write(session: AsyncSession, user_id: str, content: str, category: str) -> Memory:
    """What the person writes down. Only the very same words count as known, so nothing else disappears."""
    content = _checked(content, category)
    await _one_at_a_time(session, user_id)
    known = await session.scalars(_known(user_id))
    memory = next((memory for memory in known if _words(memory.content) == _words(content)), None)
    if memory is None:
        memory = Memory(user_id=user_id)
        session.add(memory)
    _rewrite(memory, content, category)
    _accept(memory)
    memory.edited_by_user = True
    return memory


async def change(session: AsyncSession, user_id: str, memory_id: uuid.UUID, changes: dict) -> Memory:
    """What the person changes: `content`, `category`, or `waiting` to accept one."""
    memory = await get_memory(session, user_id, memory_id)
    if changes.keys() & {"content", "category"}:
        category = changes.get("category", memory.category)
        _rewrite(memory, _checked(changes.get("content", memory.content), category), category)
        memory.edited_by_user = True
    if changes.get("waiting") is False:
        _accept(memory)
        memory.updated_at = now()
    return memory


# ---- for models and other apps ----


async def save(
    runtime: Runtime,
    me: Identity,
    content: str,
    category: str,
    *,
    chat_id: uuid.UUID | None = None,
    origin: str = "",
    waiting: bool = False,
    replaces: uuid.UUID | None = None,
) -> Memory:
    """Remember something. One that says nearly the same is updated instead of doubled.

    What the person wrote or edited themself is never changed here: then that memory comes back as it is.
    A waiting one is told to no model until the person accepts it, also not to the one that makes
    vectors, and it leaves what is known alone.
    """
    content = _checked(content, category)
    vector = None if waiting else await _vector_of(runtime, me, content)
    async with runtime.db.write() as session:
        await _one_at_a_time(session, me.user_id)
        if replaces:
            memory = await _replaceable(session, me.user_id, replaces)
        else:
            known = list(await session.scalars(_known(me.user_id)))
            if waiting:
                said = next((memory for memory in known if _words(memory.content) == _words(content)), None)
                if said:
                    return said
                known = [memory for memory in known if is_waiting(memory)]
            memory = _nearest(known, content)
            if waiting and not memory and len(known) >= MOST_WAITING:
                raise invalid(f"{MOST_WAITING} memories already wait in Podium. The person has to look at them first.")
            if memory and memory.edited_by_user:
                return memory
        if memory is None:
            memory = Memory(user_id=me.user_id)
            session.add(memory)
        _rewrite(memory, content, category, vector)
        memory.source_conversation_id = chat_id or memory.source_conversation_id
        if waiting:
            memory.is_active, memory.extra = False, {"waiting": True, "from": origin}
        else:
            _accept(memory)
    return memory


async def search(runtime: Runtime, me: Identity, question: str, limit: int = 10) -> list[Memory]:
    """The memories that fit best: by their words, and by their meaning where there is an embedding model."""
    if not question.strip():
        return []
    vector = await _vector_of(runtime, me, question)
    async with runtime.db.read() as session:
        told = list(await session.scalars(_known(me.user_id).where(Memory.is_active)))
    asked, cosines = set(_words(question)), _cosines(vector, told)
    scores = {memory.id: cosines.get(memory.id, 0) + _share(asked, _words(memory.content)) for memory in told}
    fitting = [memory for memory in told if scores[memory.id] > 0]
    return sorted(fitting, key=lambda memory: scores[memory.id], reverse=True)[:limit]


# ---- rows ----


async def _one_at_a_time(session: AsyncSession, user_id: str) -> None:
    """Two that save the same at once would not see each other, and it would be kept twice. The others wait
    until this transaction ends. SQLite has only one writer anyway."""
    await session.execute(select(User.clerk_id).where(User.clerk_id == user_id).with_for_update(key_share=True))


def _known(user_id: str) -> Select[tuple[Memory]]:
    """Told or waiting, newest first. Rows that are neither were forgotten by an older Podium."""
    shown = or_(Memory.is_active, Memory.extra["waiting"].as_boolean())
    return select(Memory).where(Memory.user_id == user_id, shown).order_by(Memory.updated_at.desc())


def _checked(content: str, category: str) -> str:
    """On one line: memories stand in a list when a model is told about them."""
    content = " ".join(storable(content).split())
    if not content:
        raise invalid("A memory needs some text.")
    if len(content) > LONGEST:
        raise invalid(f"A memory is a sentence or two. This one has more than {LONGEST:,} characters.")
    if category not in get_args(Category):
        raise invalid("A memory is a fact, a preference or context.")
    return content


async def _replaceable(session: AsyncSession, user_id: str, memory_id: uuid.UUID) -> Memory:
    memory = await get_memory(session, user_id, memory_id)
    if not memory.is_active:
        raise not_found("memory")
    if memory.edited_by_user:
        message = "The person wrote this memory themself, so only they can change it."
        raise Problem(409, "written_by_person", message)
    return memory


def _rewrite(memory: Memory, content: str, category: str, vector: tuple[str, bytes] | None = None) -> None:
    memory.content, memory.category = content, category
    memory.embedding_model, memory.embedding = vector or (None, None)
    memory.updated_at = now()


def _accept(memory: Memory) -> None:
    memory.is_active = True
    memory.extra = {name: value for name, value in (memory.extra or {}).items() if name != "waiting"} or None


# ---- comparing ----


def _words(text: str) -> list[str]:
    return [word for word in _WORD.findall(text.casefold()) if word not in _ARTICLES]


def _nearest(known: list[Memory], content: str) -> Memory | None:
    """The memory that says nearly the same, if there is one. Its place is taken, so nothing may get lost:
    where each of the two has a word of its own, they can be about two different people."""
    words = set(_words(content))

    def closeness(memory: Memory) -> float:
        others = set(_words(memory.content))
        if not (words <= others or others <= words):
            return 0
        return len(words & others) / max(len(words | others), 1)

    best = max(known, key=closeness, default=None)
    return best if best and closeness(best) >= NEARLY_THE_SAME else None


def _share(asked: set[str], words: list[str]) -> float:
    """How many of the words asked for occur. "dogs" finds "dog", and "program" finds "programming"."""
    found = [word for word in asked if any(_akin(word, other) for other in words)]
    return len(found) / max(len(asked), 1)


def _akin(one: str, other: str) -> bool:
    short, long = sorted((one, other), key=len)
    return short == long or (len(short) > 2 and long.startswith(short))


def _cosines(vector: tuple[str, bytes] | None, known: list[Memory]) -> dict[uuid.UUID, float]:
    """How close memories are in meaning. Vectors of different models have nothing to do with each other."""
    from app.services import embeddings

    if vector is None:
        return {}
    model, question = vector
    same = [m for m in known if m.embedding_model == model and m.embedding and len(m.embedding) == len(question)]
    if not same:
        return {}
    cosines = embeddings.similarities(question, [memory.embedding for memory in same])
    return {memory.id: float(cosine) for memory, cosine in zip(same, cosines, strict=True)}


async def _vector_of(runtime: Runtime, me: Identity, text: str) -> tuple[str, bytes] | None:
    """The vector of a text and the name of its model. None when only words can be compared.

    Memories that have no vector of this model yet get theirs on the way: the ones the person wrote,
    and all of them after another model was chosen.
    """
    from app.services import embeddings

    embedder = await embeddings.embedder_for(runtime, me)
    if embedder is None:
        return None
    without = (
        select(Memory.id, Memory.content)
        .where(Memory.user_id == me.user_id, Memory.is_active, Memory.embedding_model.is_distinct_from(embedder.name))
        .order_by(Memory.updated_at.desc())
        .limit(VECTORS_AT_ONCE)
    )
    async with runtime.db.read() as session:
        late = (await session.execute(without)).all()
    try:
        async with asyncio.timeout(EMBEDDING_SECONDS):
            vector, *others = await embedder([text, *(memory.content for memory in late)])
    except (ProviderError, TimeoutError) as error:
        logger.info("Comparing memories by words only, %s did not answer: %s", embedder.name, error)
        return None
    if late:
        async with runtime.db.write() as session:
            for memory, made in zip(late, others, strict=True):
                unchanged = Memory.id == memory.id, Memory.content == memory.content
                values = {"embedding": made, "embedding_model": embedder.name}
                await session.execute(update(Memory).where(*unchanged).values(values))
    return embedder.name, vector
