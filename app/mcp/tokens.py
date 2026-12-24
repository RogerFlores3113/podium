"""Tokens that let other apps use /mcp. They open nothing else.

Only a hash is stored, so a token is shown once and a stolen database lets nobody in. A plain
SHA-256 is enough here: there is no list of likely tokens to try, as there would be for passwords.
"""

import hashlib
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Database, now
from app.errors import not_found
from app.models import ApiToken
from app.services.encryption import hint

PREFIX = "pod_"  # tells people, and programs that look for leaked keys, what this is
A_MINUTE = timedelta(minutes=1)


async def create(session: AsyncSession, user_id: str, name: str) -> tuple[ApiToken, str]:
    """The row, and the token itself. Nobody can see the token again after this."""
    token = PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(user_id=user_id, name=name, token_hash=_hash(token), hint=hint(token))
    session.add(row)
    await session.flush()
    return row, token


async def list_tokens(session: AsyncSession, user_id: str) -> list[ApiToken]:
    query = select(ApiToken).where(ApiToken.user_id == user_id)
    return list(await session.scalars(query.order_by(ApiToken.created_at.desc())))


async def delete(session: AsyncSession, user_id: str, token_id: uuid.UUID) -> None:
    row = await session.get(ApiToken, token_id)
    if row is None or row.user_id != user_id:
        raise not_found("token")
    await session.delete(row)


async def find(session: AsyncSession, token: str) -> ApiToken | None:
    return await session.scalar(select(ApiToken).where(ApiToken.token_hash == _hash(token)))


async def note_use(db: Database, row: ApiToken) -> None:
    """Helps the person see which tokens nobody needs. Once a minute is enough for that."""
    if row.last_used_at and now() - row.last_used_at < A_MINUTE:
        return
    async with db.write() as session:
        await session.execute(update(ApiToken).where(ApiToken.id == row.id).values(last_used_at=now()))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
