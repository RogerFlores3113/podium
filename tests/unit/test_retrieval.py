"""Finding passages by their words and by their meaning, and never those of somebody else."""

import asyncio
import uuid

import pytest
from sqlalchemy import select, update

from app.auth import Identity
from app.models import Chunk, Connection, Conversation, File, Project, User
from app.providers.base import ProviderError
from app.services import retrieval
from app.services.retrieval import fuse, search
from tests.fakes.scripted import ScriptedAdapter

ME = Identity("local")
MEANINGS = {"dog": [1.0, 0.0, 0.0], "puppy": [0.9, 0.1, 0.0], "tax": [0.0, 1.0, 0.0]}


async def add_file(runtime, name, *passages, status="ready", page=None, user_id="local", **place):
    async with runtime.db.write() as session:
        file = File(user_id=user_id, name=name, kind="text", storage_path=name, status=status, **place)
        session.add(file)
        await session.flush()
        for index, content in enumerate(passages):
            session.add(Chunk(file_id=file.id, user_id=user_id, content=content, chunk_index=index, page=page))
    return file.id


async def texts(runtime, question, file_ids=None, **options) -> list[str]:
    return [passage.text for passage in await search(runtime, ME, question, file_ids, **options)]


@pytest.fixture
async def model(runtime, monkeypatch) -> ScriptedAdapter:
    """An embedding model that knows a few words, chosen by the person."""

    async def embed(_http, _target, _model, texts):
        return [next((m for word, m in MEANINGS.items() if word in text), [0.0, 0.0, 1.0]) for text in texts]

    adapter = ScriptedAdapter()
    adapter.embed = embed
    monkeypatch.setattr("app.services.embeddings.adapter_for", lambda _protocol: adapter)
    async with runtime.db.write() as session:
        connection = Connection(user_id="local", name="A", preset="custom", protocol="openai-chat", base_url="http://m")
        session.add(connection)
        await session.flush()
        chosen = {"connection_id": str(connection.id), "model_id": "embed"}
        await session.execute(update(User).values(settings={"embedding_model": chosen}))
    return adapter


async def vectors_made(runtime) -> None:
    """Waits for the vectors a search has made in the background."""
    async with asyncio.timeout(5):
        while True:
            async with runtime.db.read() as session:
                if await session.scalar(select(Chunk.id).where(Chunk.embedding_model.is_(None)).limit(1)) is None:
                    return
            await asyncio.sleep(0.01)


# ---- by words ----


async def test_a_passage_is_found_by_its_words_and_says_where_it_stands(runtime):
    file_id = await add_file(runtime, "trip.pdf", "The hotel is in Lisbon.", "The flight leaves at noon.", page=3)
    [passage] = await search(runtime, ME, "Which hotel?", None)
    assert (passage.file_id, passage.file_name, passage.page) == (file_id, "trip.pdf", 3)
    assert passage.text == "The hotel is in Lisbon."
    assert passage.score > 0


async def test_the_best_passages_come_first_and_no_more_than_asked_for(runtime):
    await add_file(runtime, "a.txt", "red", "red green", "red green blue", "nothing")
    assert await texts(runtime, "red green blue", limit=2) == ["red green blue", "red green"]


async def test_words_that_stand_everywhere_do_not_count(runtime):
    await add_file(runtime, "a.txt", "what is the matter with this and that", "a hotel by the sea")
    assert await texts(runtime, "What is the name of the hotel?") == ["a hotel by the sea"]
    assert await texts(runtime, "What is this?") == ["what is the matter with this and that"]


async def test_a_question_without_words_finds_nothing(runtime):
    await add_file(runtime, "a.txt", "something")
    assert await texts(runtime, " ?! ") == []
    assert await texts(runtime, "") == []


async def test_without_given_files_only_the_library_is_searched(runtime):
    async with runtime.db.write() as session:
        chat, project = Conversation(user_id="local"), Project(user_id="local", name="P")
        session.add_all([chat, project])
    await add_file(runtime, "chat.txt", "apple in a chat", conversation_id=chat.id)
    await add_file(runtime, "project.txt", "apple in a project", project_id=project.id)
    await add_file(runtime, "library.txt", "apple in the library")
    assert await texts(runtime, "apple") == ["apple in the library"]


async def test_only_the_given_files_are_searched_even_when_others_fit_far_better(runtime):
    wanted = await add_file(runtime, "a.txt", "an apple among many other words that make it fit less well")
    await add_file(runtime, "b.txt", *["apple"] * 300)
    assert await texts(runtime, "apple", [wanted]) == ["an apple among many other words that make it fit less well"]
    assert await texts(runtime, "apple", []) == []


async def test_a_person_can_have_more_files_than_a_database_takes_values(runtime, model):
    file = await add_file(runtime, "a.txt", "A dog.")
    assert await texts(runtime, "dog", [file, *(uuid.uuid4() for _ in range(33_000))]) == ["A dog."]


async def test_a_question_can_be_a_whole_page(runtime):
    await add_file(runtime, "a.txt", "A dog.")
    assert await texts(runtime, "dog " + " ".join(f"word{number}" for number in range(20_000))) == ["A dog."]


async def test_the_files_of_another_person_are_never_found(runtime):
    async with runtime.db.write() as session:
        session.add(User(clerk_id="someone-else"))
    theirs = await add_file(runtime, "secret.txt", "a secret apple", user_id="someone-else")
    assert await texts(runtime, "apple") == []
    assert await texts(runtime, "apple", [theirs]) == []


async def test_a_file_that_is_still_being_read_is_not_searched(runtime):
    await add_file(runtime, "a.txt", "apple", status="processing")
    assert await texts(runtime, "apple") == []


async def test_the_same_text_in_two_files_is_found_once(runtime):
    await add_file(runtime, "a.txt", "apple pie", "apple tree")
    await add_file(runtime, "copy of a.txt", "apple pie", "apple tree")
    assert sorted(await texts(runtime, "apple", limit=2)) == ["apple pie", "apple tree"]


# ---- by meaning ----


async def test_a_passage_is_found_by_its_meaning(runtime, model):
    await add_file(runtime, "a.txt", "a puppy sleeps", "the tax is due", "nothing special")
    assert await texts(runtime, "dog") == []  # its vectors do not exist yet
    await vectors_made(runtime)
    assert await texts(runtime, "dog", limit=1) == ["a puppy sleeps"]


async def test_what_fits_by_words_and_by_meaning_comes_first(runtime, model):
    await add_file(runtime, "a.txt", "a puppy sleeps", "hot dog stand", "the tax is due")
    await texts(runtime, "dog")
    await vectors_made(runtime)
    assert await texts(runtime, "dog", limit=2) == ["hot dog stand", "a puppy sleeps"]


async def test_vectors_of_another_model_are_ignored_and_made_again(runtime, model):
    await add_file(runtime, "a.txt", "a puppy sleeps", "the tax is due")
    async with runtime.db.write() as session:
        misleading = {"embedding": b"\0" * 12, "embedding_model": "openai/old"}
        await session.execute(update(Chunk).values(misleading))
    assert await texts(runtime, "dog") == []
    async with asyncio.timeout(5):
        while await texts(runtime, "dog", limit=1) != ["a puppy sleeps"]:
            await asyncio.sleep(0.02)
    async with runtime.db.read() as session:
        assert set(await session.scalars(select(Chunk.embedding_model))) == {"custom/embed"}


async def test_a_model_that_fails_leaves_the_search_by_words(runtime, model):
    async def embed(*_):
        raise ProviderError("unavailable", "The provider is down.")

    model.embed = embed
    await add_file(runtime, "a.txt", "a dog barks", "a puppy sleeps")
    assert await texts(runtime, "dog") == ["a dog barks"]


async def test_nobody_waits_long_for_a_slow_model(runtime, model, monkeypatch):
    async def embed(*_):
        await asyncio.sleep(30)

    model.embed = embed
    monkeypatch.setattr(retrieval, "PATIENCE", 0.05)
    await add_file(runtime, "a.txt", "a dog barks", "a puppy sleeps")
    async with asyncio.timeout(5):
        assert await texts(runtime, "dog") == ["a dog barks"]


async def test_the_meaning_only_counts_in_the_files_that_are_searched(runtime, model):
    await add_file(runtime, "a.txt", "a puppy sleeps")
    other = await add_file(runtime, "b.txt", "the tax is due")
    await texts(runtime, "dog")
    await vectors_made(runtime)
    assert await texts(runtime, "dog", [other]) == ["the tax is due"]


# ---- one ranking out of two ----


async def test_vectors_of_another_length_do_not_count_as_a_hit(runtime, model):
    """Two servers can call different models by the same name."""
    await add_file(runtime, "a.txt", "nothing alike")
    async with runtime.db.write() as session:
        await session.execute(update(Chunk).values(embedding=bytes(16), embedding_model="custom/embed"))
    assert await texts(runtime, "dog") == []


def test_a_place_in_both_rankings_beats_the_first_place_in_one():
    assert list(fuse([1, 2], [3, 2])) == [2, 1, 3]


def test_no_rankings_give_no_ranking():
    assert fuse([], []) == {}
