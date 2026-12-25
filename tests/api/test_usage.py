"""What the models used, over HTTP."""

from datetime import date, timedelta

import pytest

from app.models import UsageDay
from app.providers.base import ModelInfo, Price, Target, Usage
from app.services import usage

TODAY = date.today()


@pytest.fixture
def used(runtime):
    """Puts one day of one model into the sums."""

    async def used(model="small", days_ago=0, user="local", **sums):
        about = {"connection_id": "c1", "connection": "Mine", "model_id": model, "model": model.title()}
        numbers = {name: 0 for name in usage.SUMS} | sums
        async with runtime.db.write() as session:
            session.add(UsageDay(user_id=user, day=TODAY - timedelta(days=days_ago), **about, **numbers))

    return used


async def test_a_visitor_sees_nothing(visitor):
    assert (await visitor.get("/api/usage")).status_code == 401


async def test_days_are_added_up_by_model_with_the_most_expensive_first(client, used):
    await used("small", days_ago=1, replies=2, input=100, output=10, cost=0.5)
    await used("small", replies=1, input=50, output=5, cached=20, cost=0.25)
    await used("large", replies=1, input=10, output=1, cost=3)
    await used("home", replies=7, input=9_000, output=100, unpriced=7)
    await used("small", user="someone", replies=9, cost=9)
    rows = (await client.get("/api/usage")).json()
    assert [(row["model_id"], row["replies"], row["cost"]) for row in rows] == [
        ("large", 1, 3),
        ("small", 3, 0.75),
        ("home", 7, 0),
    ]
    assert (rows[1]["input"], rows[1]["output"], rows[1]["cached"], rows[1]["model"]) == (150, 15, 20, "Small")
    assert rows[2]["unpriced"] == 7


async def test_only_days_from_the_given_one_on_count(client, used):
    await used(days_ago=40, replies=1, cost=1)
    await used(days_ago=2, replies=1, cost=2)
    since = (TODAY - timedelta(days=30)).isoformat()
    assert [row["cost"] for row in (await client.get("/api/usage", params={"since": since})).json()] == [2]
    assert (await client.get("/api/usage", params={"since": (TODAY + timedelta(days=1)).isoformat()})).json() == []


async def test_a_model_that_was_renamed_shows_its_last_name(runtime, client):
    here = Target("c1", "Mine", "custom", "openai-chat", "http://model")
    numbers = {"input": 1, "output": 1, "cached": 0, "cost": None}
    await usage.add(runtime.db, "local", here, ModelInfo(id="m", name="Old"), numbers, replies=1)
    await usage.add(runtime.db, "local", here, ModelInfo(id="m", name="New"), numbers, replies=1)
    [row] = (await client.get("/api/usage")).json()
    assert (row["model"], row["replies"], row["unpriced"], row["cost"]) == ("New", 2, 2, 0)


def test_the_price_is_what_the_provider_says_else_the_list_price_else_unknown():
    model = ModelInfo(id="m", price=Price(input=1, output=10, cached=0.1))
    used = Usage(input=1_000_000, output=100_000, cached=500_000)
    assert usage.cost_of(model, used) == pytest.approx(0.5 + 1 + 0.05)
    assert usage.cost_of(model, Usage(input=5, cost=0.2)) == 0.2
    assert usage.cost_of(ModelInfo(id="m"), used) is None
