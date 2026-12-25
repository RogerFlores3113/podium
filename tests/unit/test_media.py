"""Asking the chosen models for a picture, and for the words of a recording."""

import asyncio

import pytest

from app.auth import Identity
from app.errors import Problem
from app.models import Connection
from app.providers.base import Drawn, Image, ModelInfo, Price, ProviderError, Recording, Usage, WrittenDown
from app.services import media, usage
from app.services.user_settings import ModelRef

ME = Identity("local")
FOX = Image(b"\x89PNG\r\n\x1a\nfox", "image/png")
SPOKEN = Recording(b"RIFF spoken", "audio/wav")


class Studio:
    """Stands in for every adapter. `answer` is what comes back: a result, an error, or something to wait for."""

    def __init__(self):
        self.answer = None
        self.asked = []

    async def draw(self, _http, target, drawing):
        return await self._answer(target, drawing)

    async def transcribe(self, _http, target, model, recording):
        return await self._answer(target, model, recording)

    async def _answer(self, target, *asked):
        self.asked.append((target.name, *asked))
        if isinstance(self.answer, asyncio.Event):
            await self.answer.wait()
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def studio(monkeypatch) -> Studio:
    studio = Studio()
    monkeypatch.setattr(media, "adapter_for", lambda _protocol: studio)
    return studio


@pytest.fixture
async def chosen(runtime) -> ModelRef:
    model = ModelInfo(id="paint-1", kind="image", price=Price(input=5, output=30))
    row = Connection(user_id="local", name="Studio", preset="custom", protocol="openai-chat", base_url="http://studio")
    row.models = [model.model_dump(mode="json", exclude_none=True)]
    async with runtime.db.write() as session:
        session.add(row)
    return ModelRef(connection_id=row.id, model_id="paint-1")


async def spent(runtime) -> list[tuple]:
    async with runtime.db.read() as session:
        return [(row.model, row.input, row.output, row.cost) for row in await usage.totals(session, "local")]


async def test_a_picture_is_asked_of_the_chosen_model_and_its_price_counted(runtime, studio, chosen):
    studio.answer = Drawn([FOX], Usage(input=1_000, output=2_000))
    assert await media.draw(runtime, ME, chosen, "A fox", "wide", [FOX]) == [FOX]
    [(name, drawing)] = studio.asked
    assert (name, drawing.model.id, drawing.prompt, drawing.shape) == ("Studio", "paint-1", "A fox", "wide")
    assert drawing.given == [FOX]
    assert await spent(runtime) == [("paint-1", 1_000, 2_000, pytest.approx(0.065))]


async def test_a_recording_is_written_down_by_the_chosen_model(runtime, studio, chosen):
    studio.answer = WrittenDown("Hello there.", Usage())
    assert await media.write_down(runtime, ME, chosen, SPOKEN) == "Hello there."
    assert studio.asked == [("Studio", "paint-1", SPOKEN)]
    assert await spent(runtime) == [], "it is paid by the minute, and nobody said how much"


async def test_a_price_that_comes_without_tokens_counts(runtime, studio, chosen):
    studio.answer = WrittenDown("Hello.", Usage(cost=0.002))
    await media.write_down(runtime, ME, chosen, SPOKEN)
    assert await spent(runtime) == [("paint-1", 0, 0, pytest.approx(0.002))]


async def test_what_was_paid_for_is_not_lost_when_it_cannot_be_counted(runtime, studio, chosen, monkeypatch):
    async def busy(*_args, **_more):
        raise OSError("the database is locked")

    monkeypatch.setattr(usage, "add", busy)
    studio.answer = Drawn([FOX], Usage(input=1_000, output=2_000))
    assert await media.draw(runtime, ME, chosen, "A fox", None, []) == [FOX]


async def test_a_refusal_keeps_what_the_provider_said(runtime, studio, chosen):
    studio.answer = ProviderError("invalid_request", "Studio refused the request.", "Not allowed by the safety system.")
    with pytest.raises(Problem) as caught:
        await media.draw(runtime, ME, chosen, "A fox", None, [])
    assert (caught.value.kind, caught.value.detail) == ("invalid_request", "Not allowed by the safety system.")


async def test_a_provider_that_never_answers_is_given_up(runtime, studio, chosen, monkeypatch):
    monkeypatch.setattr(media, "SECONDS", 0.01)
    studio.answer = asyncio.Event()
    with pytest.raises(Problem, match="Studio took too long"):
        await media.write_down(runtime, ME, chosen, SPOKEN)


async def test_a_connection_of_somebody_else_is_out_of_reach(runtime, studio, chosen):
    with pytest.raises(Problem, match="does not exist"):
        await media.draw(runtime, Identity("somebody-else"), chosen, "A fox", None, [])
    assert studio.asked == []
