"""Vectors: made with the model a person chose, kept next to its name, and compared."""

import asyncio
import uuid

import numpy
import pytest
from sqlalchemy import delete, select, update

from app.auth import Identity
from app.models import Chunk, Connection, File, User
from app.providers.base import ProviderError
from app.services import embeddings
from app.services.embeddings import Embedder, complete, embedder_for, similarities
from tests.fakes.scripted import ScriptedAdapter

ME = Identity("local")


def numbers(vector: bytes) -> list[float]:
    return [round(float(number), 4) for number in numpy.frombuffer(vector, "<f4")]


def answering(vectors) -> Embedder:
    async def ask(_texts):
        return vectors

    return Embedder("test/model", ask)


@pytest.fixture
def adapter(monkeypatch) -> ScriptedAdapter:
    scripted = ScriptedAdapter()
    monkeypatch.setattr("app.services.embeddings.adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
async def connection(runtime) -> Connection:
    """A connection whose model "embed" the person chose for searching."""
    async with runtime.db.write() as session:
        connection = Connection(
            user_id="local", name="A", preset="custom", protocol="openai-chat", base_url="http://model"
        )
        session.add(connection)
    await choose(runtime, connection)
    return connection


async def choose(runtime, connection, model="embed"):
    chosen = {"embedding_model": {"connection_id": str(connection.id), "model_id": model}}
    async with runtime.db.write() as session:
        await session.execute(update(User).where(User.clerk_id == "local").values(settings=chosen))


async def file_with(runtime, *contents, model=None) -> uuid.UUID:
    async with runtime.db.write() as session:
        file = File(user_id="local", name="a.txt", kind="text", storage_path="a", status="ready")
        session.add(file)
        await session.flush()
        for index, content in enumerate(contents):
            vector = b"\0" * 8 if model else None
            row = {"content": content, "chunk_index": index, "embedding": vector, "embedding_model": model}
            session.add(Chunk(file_id=file.id, user_id="local", **row))
    return file.id


async def models_of(runtime, file_id) -> list[str | None]:
    async with runtime.db.read() as session:
        query = select(Chunk.embedding_model).where(Chunk.file_id == file_id).order_by(Chunk.chunk_index)
        return list(await session.scalars(query))


# ---- asking the model ----


async def test_every_vector_has_length_one():
    assert [numbers(vector) for vector in await answering([[3.0, 4.0], [0.0, -2.0]])(["a", "b"])] == [
        [0.6, 0.8],
        [0.0, -1.0],
    ]


async def test_many_texts_go_out_in_several_requests_and_come_back_in_order():
    sizes = []

    async def ask(texts):
        sizes.append(len(texts))
        return [[1.0, float(text)] for text in texts]

    vectors = await Embedder("test/model", ask)([str(number) for number in range(250)])
    assert sizes == [100, 100, 50]
    directions = [numpy.frombuffer(vector, "<f4") for vector in vectors]
    assert [round(float(second / first)) for first, second in directions] == list(range(250))


async def test_a_text_too_long_for_a_model_is_cut():
    lengths = []

    async def ask(texts):
        lengths.extend(len(text) for text in texts)
        return [[1.0]] * len(texts)

    await Embedder("test/model", ask)(["x" * 100_000, "short"])
    assert lengths == [8_000, 5]


async def test_a_vector_of_zeros_stays_as_it_is():
    [vector] = await answering([[0.0, 0.0]])(["a"])
    assert numbers(vector) == [0, 0]


async def test_nothing_is_asked_for_no_texts():
    assert await answering("not used")([]) == []


@pytest.mark.parametrize(
    "answer", [[], [[1.0]], [[1.0, 2.0], [3.0]], [["a"], ["b"]], [[1.0], [float("nan")]], [[], []]]
)
async def test_an_answer_without_one_vector_for_each_text_is_refused(answer):
    with pytest.raises(ProviderError) as refused:
        await answering(answer)(["one", "two"])
    assert refused.value.kind == "bad_response"


# ---- comparing ----


async def test_what_points_the_same_way_is_similar():
    question, same, opposite, unrelated = await answering([[1.0, 0.0], [5.0, 0.0], [-1.0, 0.0], [0.0, 1.0]])(
        list("abcd")
    )
    assert similarities(question, [same, opposite, unrelated]).tolist() == [1, -1, 0]


def test_a_vector_of_another_length_is_not_similar():
    question, longer = numpy.ones(1, "<f4").tobytes(), numpy.ones(2, "<f4").tobytes()
    assert similarities(question, [longer, question, b""]).tolist() == [0, 1, 0]
    assert similarities(question, []).tolist() == []


# ---- the model a person chose ----


async def test_the_embedder_is_named_after_its_provider_and_model(runtime, connection, adapter):
    embedder = await embedder_for(runtime, ME)
    assert embedder.name == "custom/embed"
    [vector] = await embedder(["abc"])
    assert numbers(vector) == [0.9487, 0.3162]


async def test_without_a_chosen_model_there_is_no_embedder(runtime):
    assert await embedder_for(runtime, ME) is None


@pytest.mark.parametrize(
    "change", [{"enabled": False}, {"key_env": "PODIUM_TEST_MISSING"}, {"user_id": "someone-else"}, None]
)
async def test_a_connection_that_cannot_be_used_gives_no_embedder(runtime, connection, change):
    async with runtime.db.write() as session:
        where = Connection.id == connection.id
        session.add(User(clerk_id="someone-else"))
        await session.flush()
        await session.execute(
            update(Connection).where(where).values(change) if change else delete(Connection).where(where)
        )
    assert await embedder_for(runtime, ME) is None


# ---- vectors for passages ----


async def test_passages_get_the_vectors_they_lack(runtime, connection, adapter):
    new, old = await file_with(runtime, "one", "two"), await file_with(runtime, "three", model="openai/other")
    await complete(runtime, ME, [new, old])
    assert await models_of(runtime, new) == ["custom/embed", "custom/embed"]
    assert await models_of(runtime, old) == ["custom/embed"]
    async with runtime.db.read() as session:
        vector = await session.scalar(select(Chunk.embedding).where(Chunk.content == "three"))
    assert numbers(vector) == [0.9806, 0.1961]


async def test_passages_that_have_their_vector_are_left_alone(runtime, connection, adapter):
    file_id = await file_with(runtime, "one", model="custom/embed")
    await complete(runtime, ME, [file_id])
    async with runtime.db.read() as session:
        assert await session.scalar(select(Chunk.embedding)) == b"\0" * 8


async def test_without_a_chosen_model_no_vectors_are_made(runtime):
    file_id = await file_with(runtime, "one")
    await complete(runtime, ME, [file_id])
    assert await models_of(runtime, file_id) == [None]


async def test_the_files_of_another_person_are_left_alone(runtime, connection, adapter):
    file_id = await file_with(runtime, "one")
    async with runtime.db.write() as session:
        session.add(User(clerk_id="someone-else"))
        await session.flush()
        await session.execute(update(Chunk).values(user_id="someone-else"))
    await complete(runtime, ME, [file_id])
    assert await models_of(runtime, file_id) == [None]


async def test_a_model_that_fails_leaves_the_rest_for_the_next_time(runtime, connection, adapter, monkeypatch):
    monkeypatch.setattr(embeddings, "BATCH", 2)
    file_id, asked = await file_with(runtime, "one", "two", "three"), []

    async def embed(_http, _target, _model, texts):
        asked.append(texts)
        if len(asked) == 2:
            raise ProviderError("rate_limited", "Too many requests.")
        return [[1.0]] * len(texts)

    monkeypatch.setattr(adapter, "embed", embed)
    await complete(runtime, ME, [file_id])
    assert await models_of(runtime, file_id) == ["custom/embed", "custom/embed", None]
    await complete(runtime, ME, [file_id])
    assert await models_of(runtime, file_id) == ["custom/embed"] * 3
    assert asked == [["one", "two"], ["three"], ["three"]]


async def test_two_searches_at_once_do_not_make_the_same_vectors_twice(runtime, connection, adapter, monkeypatch):
    file_id, asked = await file_with(runtime, "one"), []

    async def embed(_http, _target, _model, texts):
        asked.append(texts)
        await asyncio.sleep(0.05)
        return [[1.0]] * len(texts)

    monkeypatch.setattr(adapter, "embed", embed)
    await asyncio.gather(complete(runtime, ME, [file_id]), complete(runtime, ME, [file_id]))
    assert asked == [["one"]]


async def test_a_file_that_is_deleted_meanwhile_does_no_harm(runtime, connection, adapter, monkeypatch):
    file_id = await file_with(runtime, "one")

    async def embed(_http, _target, _model, texts):
        async with runtime.db.write() as session:
            await session.execute(delete(File))
        return [[1.0]] * len(texts)

    monkeypatch.setattr(adapter, "embed", embed)
    await complete(runtime, ME, [file_id])
    assert await models_of(runtime, file_id) == []
