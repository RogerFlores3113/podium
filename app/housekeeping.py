"""Clears away what nobody can reach any more. Runs at start and every hour."""

from datetime import timedelta

from sqlalchemy import and_, delete, or_, select

from app.config import settings
from app.db import now
from app.models import (
    ApiToken,
    Connection,
    Conversation,
    File,
    Import,
    McpServer,
    Memory,
    Project,
    Prompt,
    Secret,
    SignIn,
    Skill,
    UsageDay,
    User,
)
from app.runtime import Runtime
from app.search import tidy
from app.services import files

HOUR = 3600
A_DAY = timedelta(days=1)
A_MONTH = timedelta(days=30)
OWNED = (Conversation, File, Project, Import, Memory, Prompt, Skill, McpServer, ApiToken, Secret, UsageDay, Connection)


def begin(runtime: Runtime) -> None:
    runtime.jobs.every(HOUR, lambda: clean_up(runtime))


async def clean_up(runtime: Runtime) -> None:
    await _drop_chats_nobody_sees(runtime)
    await _drop_old_sign_ins(runtime)
    if settings.hosted:
        await _drop_old_guests(runtime)
    await files.delete_lost_contents(runtime)
    await tidy(runtime.db)


async def _drop_chats_nobody_sees(runtime: Runtime) -> None:
    """Temporary chats a day after their last message, and after a month those that got a file but never a message.
    The browser keeps what is typed in such a chat, and its file should be there as long."""
    unseen = or_(
        and_(Conversation.temporary, Conversation.updated_at < now() - A_DAY),
        and_(Conversation.leaf_id.is_(None), Conversation.updated_at < now() - A_MONTH),
    )
    # Looked up again for the second step: the person can keep a chat, or write in it, at this very moment.
    await files.delete_with_contents(runtime, File.conversation_id.in_(select(Conversation.id).where(unseen)))
    async with runtime.db.write() as session:
        await session.execute(delete(Conversation).where(unseen))


async def _drop_old_sign_ins(runtime: Runtime) -> None:
    async with runtime.db.write() as session:
        await session.execute(delete(SignIn).where(SignIn.expires_at < now()))


async def _drop_old_guests(runtime: Runtime) -> None:
    """A guest and everything of theirs, once their token has ended."""
    ended = now() - timedelta(hours=settings.guest_session_duration_hours)
    async with runtime.db.read() as session:
        guests = list(await session.scalars(select(User.clerk_id).where(User.is_guest, User.created_at < ended)))
    for guest in guests:
        await files.delete_with_contents(runtime, File.user_id == guest)
        async with runtime.db.write() as session:
            for table in OWNED:
                await session.execute(delete(table).where(table.user_id == guest))
            await session.execute(delete(User).where(User.clerk_id == guest))
