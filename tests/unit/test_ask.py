"""Small questions to a model, and which model gets them."""

import asyncio

import pytest

from app.auth import Identity
from app.models import Connection, Conversation
from app.providers.base import (
    Done,
    ModelInfo,
    Price,
    ProviderError,
    Reasoning,
    ReasoningDelta,
    Target,
    TextDelta,
    Usage,
)
from app.services import ask, usage
from app.services.user_settings import ModelRef, UserSettings
from tests.fakes.scripted import ScriptedAdapter

ME = Identity("local")
TARGET = Target("id", "Scripted", "custom", "openai-chat", "http://model")


@pytest.fixture
def model(monkeypatch):
    scripted = ScriptedAdapter()
    monkeypatch.setattr(ask, "adapter_for", lambda _protocol: scripted)
    return scripted


@pytest.fixture
async def connection(runtime):
    async with runtime.db.write() as session:
        row = Connection(user_id="local", name="A", preset="custom", protocol="openai-chat", base_url="http://model")
        session.add(row)
    return row


async def test_only_the_text_of_the_answer_comes_back(runtime, model):
    model.will(ReasoningDelta("hm"), TextDelta("Good "), TextDelta("name"), Done("stop"))
    assert await ask.ask(runtime, ME, TARGET, ModelInfo(id="m"), "Name it", "A chat") == "Good name"
    assert (model.requests[0].system, model.requests[0].turns[0].blocks[0].text) == ("Name it", "A chat")


@pytest.mark.parametrize(
    ("reasoning", "effort"),
    [
        (None, None),
        (Reasoning(efforts=["low", "high"], can_turn_off=True), "none"),
        (Reasoning(efforts=["low", "high"]), "low"),
        (Reasoning(), None),
    ],
)
async def test_the_model_thinks_as_little_as_it_can(runtime, model, reasoning, effort):
    await ask.ask(runtime, ME, TARGET, ModelInfo(id="m", reasoning=reasoning), "", "")
    assert model.requests[0].effort == effort


async def test_small_questions_are_added_up_as_well(runtime, model):
    priced = ModelInfo(id="m", price=Price(input=1.0, output=10.0))
    model.will(TextDelta("Name"), Usage(input=500, output=5), Done("stop"))
    await ask.ask(runtime, ME, TARGET, priced, "", "")
    model.will(Usage(input=700), ProviderError("overloaded", "Busy."))
    with pytest.raises(ProviderError):
        await ask.ask(runtime, ME, TARGET, priced, "", "")
    async with runtime.db.read() as session:
        [row] = await usage.totals(session, "local")
    assert (row.input, row.output, row.replies, round(row.cost, 6)) == (1_200, 5, 0, 0.00125)


async def test_a_refusal_and_a_model_that_never_answers_are_raised(runtime, model):
    model.will(ProviderError("rate_limit", "Slow down."))
    with pytest.raises(ProviderError):
        await ask.ask(runtime, ME, TARGET, ModelInfo(id="m"), "", "")
    model.will(asyncio.Event())
    with pytest.raises(TimeoutError):
        await ask.ask(runtime, ME, TARGET, ModelInfo(id="m"), "", "", seconds=0.01)
    assert model.closed == 2


async def test_the_chosen_helper_comes_before_the_chats_own_model(runtime, connection):
    small = ModelRef(connection_id=connection.id, model_id="small")
    chat = Conversation(settings={"model": {"connection_id": str(connection.id), "model_id": "big"}})
    assert (await ask.helper_for(runtime, ME, UserSettings(helper_model=small), chat))[1].id == "small"
    assert (await ask.helper_for(runtime, ME, UserSettings(), chat))[1].id == "big"


async def test_a_helper_whose_connection_is_gone_is_passed_over(runtime, connection):
    gone = ModelRef(connection_id="00000000-0000-0000-0000-000000000000", model_id="x")
    chat = Conversation(settings={"model": {"connection_id": str(connection.id), "model_id": "big"}})
    assert (await ask.helper_for(runtime, ME, UserSettings(helper_model=gone), chat))[1].id == "big"
    assert await ask.helper_for(runtime, ME, UserSettings(helper_model=gone), Conversation(settings={})) is None


async def test_a_helper_that_is_switched_off_is_passed_over(runtime, connection):
    async with runtime.db.write() as session:
        off = Connection(
            user_id="local", name="B", preset="custom", protocol="openai-chat", base_url="http://b", enabled=False
        )
        session.add(off)
    helper = UserSettings(helper_model=ModelRef(connection_id=off.id, model_id="small"))
    chat = Conversation(settings={"model": {"connection_id": str(connection.id), "model_id": "big"}})
    assert (await ask.helper_for(runtime, ME, helper, chat))[1].id == "big"


@pytest.mark.parametrize("stored", ["gpt-4o", {"model_id": "gpt-4o"}, {"connection_id": "1", "model_id": "x"}])
async def test_a_chat_whose_model_cannot_be_read_has_no_helper(runtime, stored):
    assert await ask.helper_for(runtime, ME, UserSettings(), Conversation(settings={"model": stored})) is None
