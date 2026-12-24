"""What models read and wrote, added up by day. Chats can be deleted, and the sum of a month stays right."""

from datetime import date

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Database
from app.models import UsageDay
from app.providers.base import ModelInfo, Target, Usage

SUMS = ("replies", "input", "output", "cached", "cost", "unpriced")


class ModelTotals(BaseModel):
    """One model, over all the days that were asked for."""

    connection_id: str
    connection: str
    model_id: str
    model: str
    replies: int  # without small questions such as the name of a chat, whose tokens are in the sums
    input: int
    output: int
    cached: int
    cost: float  # dollars, of everything whose price is known
    unpriced: int  # replies whose price nobody knows


def cost_of(model: ModelInfo, usage: Usage) -> float | None:
    """What the provider says, else the list price, else None."""
    if usage.cost is not None or model.price is None:
        return usage.cost
    price = model.price
    fresh = usage.input - usage.cached - usage.cache_write
    dollars = fresh * price.input + usage.output * price.output
    dollars += usage.cached * (price.cached if price.cached is not None else price.input)
    dollars += usage.cache_write * (price.cache_write if price.cache_write is not None else price.input)
    return dollars / 1_000_000


def _addition(insert):
    row = insert(UsageDay)
    sums = {name: getattr(UsageDay, name) + row.excluded[name] for name in SUMS}
    names = {name: row.excluded[name] for name in ("connection", "model")}
    return row.on_conflict_do_update(index_elements=list(UsageDay.__table__.primary_key), set_=sums | names)


# Once, because putting it together takes longer than running it.
ADD = {"sqlite": _addition(sqlite.insert), "postgresql": _addition(postgresql.insert)}


async def add(
    db: Database,
    user_id: str,
    target: Target,
    model: ModelInfo,
    used: dict,
    replies: int = 0,
    day: date | None = None,
) -> None:
    """`used` has input, output, cached and cost, as a message shows them.

    `day` is the date where the person is. Without it, the calendar of the computer Podium runs on counts.
    """
    row = {
        "user_id": user_id,
        "day": day or date.today(),
        "connection_id": target.id,
        "model_id": model.id[:200],
        "connection": target.name[:100],
        "model": (model.name or model.id)[:200],
        "replies": replies,
        "input": used["input"],
        "output": used["output"],
        "cached": used["cached"],
        "cost": used["cost"] or 0,
        "unpriced": replies if used["cost"] is None else 0,
    }
    async with db.write() as session:
        await session.execute(ADD["sqlite" if db.is_sqlite else "postgresql"], row)


async def totals(session: AsyncSession, user_id: str, since: date | None = None) -> list[ModelTotals]:
    """The most expensive model first, then whatever read and wrote most."""
    key = UsageDay.connection_id, UsageDay.model_id
    sums = [func.sum(getattr(UsageDay, name)).label(name) for name in SUMS]
    names = [func.max(UsageDay.connection).label("connection"), func.max(UsageDay.model).label("model")]
    query = select(*key, *names, *sums).where(UsageDay.user_id == user_id).group_by(*key)
    if since:
        query = query.where(UsageDay.day >= since)
    rows = [ModelTotals(**row._mapping) for row in await session.execute(query)]
    return sorted(rows, key=lambda row: (row.cost, row.input + row.output), reverse=True)
