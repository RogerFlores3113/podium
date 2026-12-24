"""What Podium remembers about a person."""

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Memory

ALWAYS_TOLD = 40  # the rest is found with the search_memories tool


async def always_told(session: AsyncSession, user_id: str) -> list[str]:
    """The memories every chat starts with: facts and preferences before passing context, newest first."""
    lasting_first = case((Memory.category == "context", 1), else_=0)
    query = (
        select(Memory.content)
        .where(Memory.user_id == user_id, Memory.is_active)
        .order_by(lasting_first, Memory.updated_at.desc())
        .limit(ALWAYS_TOLD)
    )
    return list(await session.scalars(query))
