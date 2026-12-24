"""People who try hosted Podium without an account. They chat on the server's own key, so all of it has an end."""

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import GUEST, Identity, identify, new_guest
from app.config import settings
from app.db import Database
from app.errors import Problem
from app.models import File, User
from app.pace import Pace
from app.services import connections

FILES = 50 * 1024 * 1024  # bytes that one guest can keep
HOUR = 3600
FROM_ONE_PLACE = 10  # new guests in an hour
TOGETHER = 300


class Door:
    """Lets guests in. Each one gets rows of their own, so there cannot be any number of them."""

    def __init__(self) -> None:
        self._from_there = Pace(FROM_ONE_PLACE, HOUR)
        self._together = Pace(TOGETHER, HOUR)

    @property
    def is_open(self) -> bool:
        return bool(settings.openai_api_key and settings.guest_jwt_secret)

    async def let_in(self, db: Database, place: str) -> tuple[str, float]:
        """The token of a new guest, and the time it ends. `place` is the address they come from."""
        if not self.is_open:
            raise Problem(503, "no_guests", "Trying Podium without an account is switched off.")
        if not (self._from_there.allows(place) and self._together.allows()):
            message = "Too many people are trying Podium at the moment. Come back in an hour, or sign in."
            raise Problem(429, "too_many_guests", message)
        token, ends = await new_guest(db)
        guest = await identify(token)
        async with db.write() as session:
            session.add(connections.lent(guest.user_id))
        return token, ends


async def count_replies(session: AsyncSession, me: Identity, replies: int) -> None:
    """Refuses more than a guest can have. What was asked for counts, also when it was stopped or deleted."""
    if not me.guest:
        return
    most = settings.guest_max_messages_per_session
    more = update(User).where(User.clerk_id == me.user_id, User.replies_asked + replies <= most)
    if not (await session.execute(more.values(replies_asked=User.replies_asked + replies))).rowcount:
        raise Problem(429, "guest_limit_reached", f"Guests can ask for {most} replies. Sign in to go on.")


async def check_room(session: AsyncSession, user_id: str, size: int) -> None:
    """Refuses a file for which a guest has no room left, in the transaction that adds it."""
    if not user_id.startswith(GUEST):
        return
    if session.get_bind().dialect.name == "postgresql":  # or files that come at once would all find the same room
        await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(user_id, 0))))
    kept = await session.scalar(select(func.coalesce(func.sum(File.size), 0)).where(File.user_id == user_id))
    if kept + size > FILES:
        raise Problem(413, "guest_limit_reached", "Guests can keep 50 MB of files. Sign in to add more.")
