"""What is remembered: near doubles, who may change what, and finding it again."""

import asyncio
import math
import struct

import pytest
from sqlalchemy import select

from app.auth import Identity
from app.db import new_id
from app.errors import Problem
from app.models import Conversation, Memory
from app.providers.base import ProviderError
from app.services import embeddings, memories

ME, OTHER = Identity("local"), Identity("someone-else")


async def rows(runtime) -> list[Memory]:
    async with runtime.db.read() as session:
        return list(await session.scalars(select(Memory).order_by(Memory.created_at)))


async def texts(runtime) -> list[str]:
    return [memory.content for memory in await rows(runtime)]


async def told(runtime) -> list[str]:
    async with runtime.db.read() as session:
        return await memories.always_told(session, "local")


async def listed(runtime, typed="") -> list[str]:
    async with runtime.db.read() as session:
        return [memory.content for memory in await memories.listed(session, "local", typed)]


async def add(runtime, content, **values) -> Memory:
    async with runtime.db.write() as session:
        memory = Memory(user_id="local", category="fact", content=content, **values)
        session.add(memory)
    return memory


async def by_hand(runtime, content, category="fact") -> Memory:
    async with runtime.db.write() as session:
        return await memories.write(session, "local", content, category)


class Embedder:
    """Puts each known text at an angle. A small angle between two means that they say the same."""

    def __init__(self, name: str = "test/small", **angles: float):
        self.name = name
        self.angles = angles
        self.asked: list[list[str]] = []

    async def __call__(self, texts):
        self.asked.append(texts)
        angles = [math.radians(self.angles[text.split()[-1]]) for text in texts]
        return [struct.pack("<2f", math.cos(angle), math.sin(angle)) for angle in angles]


@pytest.fixture
def by_meaning(monkeypatch):
    """Switches on an embedding model that puts texts at angles, by their last word."""

    def switch_on(embedder: Embedder) -> Embedder:
        async def embedder_for(_runtime, _me):
            return embedder

        monkeypatch.setattr(embeddings, "embedder_for", embedder_for)
        return embedder

    return switch_on


# ---- saving ----


async def test_a_saved_memory_is_told_to_every_chat(runtime):
    chat = Conversation(id=new_id(), user_id="local")
    async with runtime.db.write() as session:
        session.add(chat)
    saved = await memories.save(runtime, ME, "  Works as\na nurse. ", "fact", chat_id=chat.id)
    assert (saved.content, saved.category) == ("Works as a nurse.", "fact")
    assert saved.source_conversation_id == chat.id
    assert not saved.edited_by_user
    assert await told(runtime) == ["Works as a nurse."]


async def test_nearly_the_same_words_update_the_old_memory(runtime):
    old = await memories.save(runtime, ME, "User works as a nurse in the children's hospital in Berlin", "fact")
    new = await memories.save(
        runtime, ME, "The user works as a nurse in the children's hospital, in Berlin.", "context"
    )
    assert new.id == old.id
    assert await texts(runtime) == ["The user works as a nurse in the children's hospital, in Berlin."]
    assert new.category == "context" and new.updated_at > old.created_at


async def test_one_different_word_can_make_it_something_else(runtime):
    await memories.save(runtime, ME, "User's daughter Anna is allergic to peanuts", "fact")
    await memories.save(runtime, ME, "User's daughter Emma is allergic to peanuts", "fact")
    assert len(await rows(runtime)) == 2


async def test_a_long_sentence_does_not_hide_that_it_is_about_someone_else(runtime):
    about = "Has a daughter named {} who goes to school in Berlin Mitte, plays football on Tuesdays and loves drawing"
    await memories.save(runtime, ME, about.format("Anna"), "fact")
    await memories.save(runtime, ME, about.format("Marie"), "fact")
    assert await texts(runtime) == [about.format("Anna"), about.format("Marie")]


async def test_what_the_person_wrote_or_edited_is_never_overwritten(runtime):
    written = await by_hand(runtime, "I work as a nurse in Berlin")
    kept = await memories.save(runtime, ME, "I work as a nurse in Berlin!", "context")
    assert (kept.id, kept.content, kept.category) == (written.id, "I work as a nurse in Berlin", "fact")
    assert await texts(runtime) == ["I work as a nurse in Berlin"]


async def test_a_memory_of_someone_else_is_neither_found_nor_changed(runtime):
    await memories.save(runtime, OTHER, "Works as a nurse", "fact")
    await memories.save(runtime, ME, "Works as a nurse", "fact")
    assert len(await rows(runtime)) == 2
    assert len(await memories.search(runtime, ME, "nurse")) == 1


@pytest.mark.parametrize(
    ("content", "category"), [("", "fact"), (" \n", "fact"), ("x" * 1_001, "fact"), ("a", "secret")]
)
async def test_what_is_no_memory_is_refused(runtime, content, category):
    with pytest.raises(Problem) as problem:
        await memories.save(runtime, ME, content, category)
    assert problem.value.kind == "invalid"
    assert await rows(runtime) == []


# ---- memories from outside ----


async def test_signs_that_a_database_refuses_are_left_out(runtime):
    await memories.save(runtime, ME, "Has a\0 dog \ud83d", "fact")
    await by_hand(runtime, "Has a\0 cat")
    assert await texts(runtime) == ["Has a dog \ufffd", "Has a cat"]


async def test_the_same_saved_several_times_at_once_is_kept_once(runtime):
    await asyncio.gather(*(memories.save(runtime, ME, "Has a dog", "fact") for _ in range(5)))
    assert await texts(runtime) == ["Has a dog"]
    await asyncio.gather(*(by_hand(runtime, "Has a cat") for _ in range(5)))
    assert await texts(runtime) == ["Has a dog", "Has a cat"]


async def test_a_waiting_memory_is_seen_but_not_told(runtime):
    saved = await memories.save(runtime, ME, "Likes tea", "preference", origin="Cursor", waiting=True)
    assert memories.is_waiting(saved) and memories.origin_of(saved) == "Cursor"
    assert await told(runtime) == []
    assert await memories.search(runtime, ME, "tea") == []
    assert await listed(runtime) == ["Likes tea"]


async def test_a_waiting_memory_never_changes_one_that_is_told(runtime):
    known = "Works as a nurse in the largest hospital of Berlin"
    await memories.save(runtime, ME, known, "fact")
    await memories.save(runtime, ME, f"{known} now", "fact", waiting=True)
    assert await told(runtime) == [known]
    await memories.save(runtime, ME, f"{known} right now", "fact", waiting=True)
    assert await texts(runtime) == [known, f"{known} right now"], "waiting ones do not double either"


async def test_other_apps_cannot_fill_the_list_without_end(runtime, monkeypatch):
    monkeypatch.setattr(memories, "MOST_WAITING", 2)
    for drink in ("tea", "coffee"):
        await memories.save(runtime, ME, f"Likes {drink}", "preference", waiting=True)
    with pytest.raises(Problem, match="wait"):
        await memories.save(runtime, ME, "Likes juice", "preference", waiting=True)
    await memories.save(runtime, ME, "Likes juice", "preference")
    assert await told(runtime) == ["Likes juice"], "what comes up in a chat has nothing to do with them"


async def test_no_model_sees_a_waiting_memory_not_even_to_compare_it(runtime, by_meaning):
    embedder = by_meaning(Embedder(dog=0, tea=90))
    await memories.save(runtime, ME, "Likes tea", "preference", waiting=True)
    await memories.save(runtime, ME, "Has a dog", "fact")
    assert embedder.asked == [["Has a dog"]]


async def test_saying_from_outside_what_is_known_adds_nothing(runtime):
    known = await memories.save(runtime, ME, "Lives in Berlin", "fact")
    again = await memories.save(runtime, ME, "lives in Berlin.", "context", origin="Cursor", waiting=True)
    assert again.id == known.id and not memories.is_waiting(again)
    (row,) = await rows(runtime)
    assert (row.content, row.category) == ("Lives in Berlin", "fact")


async def test_a_waiting_memory_that_comes_up_in_a_chat_needs_no_accepting_any_more(runtime):
    await memories.save(runtime, ME, "Lives in Berlin", "fact", origin="Cursor", waiting=True)
    await memories.save(runtime, ME, "Lives in Berlin", "fact")
    assert await told(runtime) == ["Lives in Berlin"]
    assert len(await rows(runtime)) == 1


# ---- by hand ----


async def test_writing_the_same_twice_keeps_one(runtime):
    first = await by_hand(runtime, "I like tea")
    second = await by_hand(runtime, "I like tea", "preference")
    assert first.id == second.id and second.category == "preference" and second.edited_by_user


async def test_what_the_person_writes_never_replaces_something_similar(runtime, by_meaning):
    by_meaning(Embedder(green=0, black=5))
    await by_hand(runtime, "My favourite tea is green")
    await by_hand(runtime, "My favourite tea is black")
    assert len(await rows(runtime)) == 2


async def test_editing_marks_the_memory_and_forgets_its_vector(runtime):
    memory = await add(runtime, "Likes tea", embedding=b"\0" * 8, embedding_model="test/small")
    async with runtime.db.write() as session:
        changed = await memories.change(session, "local", memory.id, {"content": " Likes coffee "})
    assert (changed.content, changed.edited_by_user, changed.embedding) == ("Likes coffee", True, None)
    assert changed.updated_at > memory.created_at


async def test_accepting_is_not_editing(runtime):
    memory = await memories.save(runtime, ME, "Likes tea", "preference", origin="Cursor", waiting=True)
    async with runtime.db.write() as session:
        accepted = await memories.change(session, "local", memory.id, {"waiting": False})
    assert not memories.is_waiting(accepted) and not accepted.edited_by_user
    assert memories.origin_of(accepted) == "Cursor"
    assert await told(runtime) == ["Likes tea"]


async def test_a_waiting_memory_can_be_put_right_before_it_is_accepted(runtime):
    memory = await memories.save(runtime, ME, "Likes tee", "fact", origin="Cursor", waiting=True)
    async with runtime.db.write() as session:
        changed = await memories.change(session, "local", memory.id, {"content": "Likes tea", "category": "preference"})
    assert (changed.content, changed.category) == ("Likes tea", "preference")
    assert memories.is_waiting(changed) and changed.edited_by_user
    assert await told(runtime) == []


async def test_only_the_owner_can_change_a_memory(runtime):
    memory = await add(runtime, "Likes tea")
    async with runtime.db.write() as session:
        with pytest.raises(Problem) as problem:
            await memories.change(session, "someone-else", memory.id, {"content": "x"})
    assert problem.value.status == 404


# ---- replacing ----


async def test_a_model_can_put_newer_knowledge_in_the_place_of_older(runtime):
    old = await memories.save(runtime, ME, "Lives in Berlin", "fact")
    new = await memories.save(runtime, ME, "Moved to Munich in May", "fact", replaces=old.id)
    assert new.id == old.id
    assert await texts(runtime) == ["Moved to Munich in May"]


async def test_a_model_cannot_replace_what_is_not_its_own(runtime):
    written = await by_hand(runtime, "I live in Berlin")
    waiting = await memories.save(runtime, ME, "Lives in Rome", "fact", waiting=True)
    theirs = await memories.save(runtime, OTHER, "Lives in Oslo", "fact")
    with pytest.raises(Problem, match="wrote this memory"):
        await memories.save(runtime, ME, "Lives in Munich", "fact", replaces=written.id)
    for memory in (waiting, theirs):
        with pytest.raises(Problem) as problem:
            await memories.save(runtime, ME, "Lives in Munich", "fact", replaces=memory.id)
        assert problem.value.status == 404
    assert "Lives in Munich" not in await texts(runtime)


# ---- the list ----


async def test_the_list_shows_the_newest_first_and_finds_by_words(runtime):
    await memories.save(runtime, ME, "Works as a nurse", "fact")
    await memories.save(runtime, ME, "Prefers ÖSTERREICH over Italy", "preference")
    await add(runtime, "forgotten by the old Podium", is_active=False)
    await add(runtime, "forgotten as well", is_active=False, extra={"other": 1})
    await memories.save(runtime, OTHER, "Likes tea", "preference")
    assert await listed(runtime) == ["Prefers ÖSTERREICH over Italy", "Works as a nurse"]
    assert await listed(runtime, "österreich PREF") == ["Prefers ÖSTERREICH over Italy"]
    assert await listed(runtime, "nothing like it") == []


# ---- finding ----


async def test_memories_are_found_by_words(runtime):
    for content in ("Has a dog called Rex", "Is learning Rust programming", "Likes tea in the morning"):
        await memories.save(runtime, ME, content, "fact")

    async def found(question, **options):
        return [memory.content for memory in await memories.search(runtime, ME, question, **options)]

    assert await found("which dogs does the user have?") == ["Has a dog called Rex"]
    assert (await found("program in rust"))[0] == "Is learning Rust programming"
    assert await found("the weather") == []
    assert await found("") == []
    assert await found("in", limit=1) == ["Likes tea in the morning"], "the newest of equals"


async def test_memories_are_found_by_meaning(runtime, by_meaning):
    embedder = by_meaning(Embedder(pet=0, dog=30, Rust=90, tea=60))
    for content in ("Has a dog", "Is learning Rust", "Likes tea"):
        await memories.save(runtime, ME, content, "fact")
    embedder.asked.clear()
    found = await memories.search(runtime, ME, "any pet", limit=2)
    assert [memory.content for memory in found] == ["Has a dog", "Likes tea"]
    assert embedder.asked == [["any pet"]], "vectors that are there are not made again"


async def test_what_only_seems_to_mean_the_same_replaces_nothing(runtime, by_meaning):
    """To an embedding model Anna and Marie are much alike."""
    by_meaning(Embedder(Anna=0, Marie=5))
    await memories.save(runtime, ME, "Has a daughter named Anna", "fact")
    await memories.save(runtime, ME, "Has a daughter named Marie", "fact")
    assert len(await rows(runtime)) == 2


async def test_vectors_of_another_model_are_made_again(runtime, by_meaning):
    await add(runtime, "Has a dog")
    await add(runtime, "Likes tea", embedding=b"\0" * 12, embedding_model="old/model")
    await add(runtime, "gone", is_active=False)
    embedder = by_meaning(Embedder(dog=0, tea=90, pet=10))
    found = await memories.search(runtime, ME, "any pet")
    assert [memory.content for memory in found] == ["Has a dog", "Likes tea"]
    assert sorted(embedder.asked[0]) == ["Has a dog", "Likes tea", "any pet"]
    kept = {memory.content: memory.embedding_model for memory in await rows(runtime)}
    assert kept == {"Has a dog": "test/small", "Likes tea": "test/small", "gone": None}


async def test_words_still_work_when_the_embedding_model_does_not(runtime, by_meaning):
    class Broken(Embedder):
        async def __call__(self, texts):
            raise ProviderError("not_running", "Ollama is not running.")

    by_meaning(Broken())
    await memories.save(runtime, ME, "Has a dog", "fact")
    assert [memory.content for memory in await memories.search(runtime, ME, "dog")] == ["Has a dog"]


async def test_context_comes_after_what_lasts(runtime):
    await memories.save(runtime, ME, "Has a dog", "fact")
    await memories.save(runtime, ME, "Plans a trip", "context")
    assert await told(runtime) == ["Has a dog", "Plans a trip"]


async def test_long_memories_leave_room_for_the_chat(runtime):
    """Forty of the longest are more than many local models can read at all."""
    for number in range(memories.ALWAYS_TOLD):
        await add(runtime, f"{number} {'x' * 990}")
    found = await told(runtime)
    assert found[0].startswith("39 ") and len(found) > 1
    assert sum(map(len, found)) <= memories.TOLD_TOGETHER
