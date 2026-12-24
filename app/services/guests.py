"""People who try hosted Podium without an account. They chat on the server's own key, so all of it has an end."""

import time
from collections import deque

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity, identify, new_guest
from app.config import settings
from app.db import Database
from app.errors import Problem
from app.models import File, User
from app.services import connections

FILES = 50 * 1024 * 1024  # bytes that one guest can keep


class Door:
    """Lets guests in. Each one gets rows of their own, so there cannot be any number of them."""

    HOUR = 3600
    FROM_ONE_PLACE = 10
    TOGETHER = 300

    def __init__(self) -> None:
        self._came: deque[tuple[float, str]] = deque()  # when, and from where

    async def let_in(self, db: Database, place: str) -> tuple[str, float]:
        """The token of a new guest, and the time it ends. `place` is the address they come from."""
        if not settings.openai_api_key:
            raise Problem(503, "no_guests", "Trying Podium without an account is switched off.")
        self._count(place)
        token, ends = await new_guest(db)
        guest = await identify(token)
        async with db.write() as session:
            session.add(connections.lent(guest.user_id))
        return token, ends

    def _count(self, place: str) -> None:
        at = time.monotonic()
        while self._came and self._came[0][0] < at - self.HOUR:
            self._came.popleft()
        from_there = sum(one == place for _, one in self._came)
        if from_there >= self.FROM_ONE_PLACE or len(self._came) >= self.TOGETHER:
            raise Problem(
                429, "too_many_guests", "Too many people are trying Podium. Come back in an hour, or sign in."
            )
        self._came.append((at, place))


async def count_replies(session: AsyncSession, me: Identity, replies: int) -> None:
    """Refuses more than a guest can have. What was asked for counts, also when it was stopped or deleted."""
    if not me.guest:
        return
    most = settings.guest_max_messages_per_session
    more = update(User).where(User.clerk_id == me.user_id, User.replies_asked + replies <= most)
    if not (await session.execute(more.values(replies_asked=User.replies_asked + replies))).rowcount:
        raise Problem(429, "guest_limit_reached", f"Guests can ask for {most} replies. Sign in to go on.")


async def check_room(session: AsyncSession, me: Identity, size: int) -> None:
    """Refuses a file for which a guest has no room left."""
    if not me.guest:
        return
    kept = await session.scalar(select(func.coalesce(func.sum(File.size), 0)).where(File.user_id == me.user_id))
    if kept + size > FILES:
        raise Problem(413, "guest_limit_reached", "Guests can keep 50 MB of files. Sign in to add more.")
