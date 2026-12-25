"""Projects: chats that share instructions and files."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import now
from app.errors import not_found
from app.models import Conversation, File, Project
from app.runtime import Runtime
from app.services import files


@dataclass(frozen=True, slots=True)
class Overview:
    project: Project
    chats: int
    files: int
    updated_at: datetime  # of its newest chat, or its own where that is later


async def listed(session: AsyncSession, user_id: str) -> list[Overview]:
    """Pinned ones first, in the order they were pinned, then the ones used last."""
    found = await _overviews(session, Project.user_id == user_id)
    pinned = sorted((one for one in found if one.project.pinned_at), key=lambda one: one.project.pinned_at)
    others = (one for one in found if not one.project.pinned_at)
    return [*pinned, *sorted(others, key=lambda one: one.updated_at, reverse=True)]


async def get_project(session: AsyncSession, user_id: str, project_id: uuid.UUID) -> Project:
    project = await session.get(Project, project_id)
    if project is None or project.user_id != user_id:
        raise not_found("project")
    return project


async def change(session: AsyncSession, user_id: str, project_id: uuid.UUID, changes: dict) -> Overview:
    """What is in `changes`: `name`, `instructions`, `pinned`, and `settings`, which are merged."""
    project = await get_project(session, user_id, project_id)
    if "pinned" in changes:
        project.pinned_at = now() if changes["pinned"] else None
    if "name" in changes:
        project.name = changes["name"]
    if "instructions" in changes:
        project.instructions = changes["instructions"]
    if "settings" in changes:
        project.settings = project.settings | changes["settings"]
    if changes.keys() - {"pinned"}:
        project.updated_at = now()
    await session.flush()
    return (await _overviews(session, Project.id == project_id))[0]


async def delete(runtime: Runtime, user_id: str, project_id: uuid.UUID) -> None:
    """Its files go with it. Its chats stay, outside of any project."""
    async with runtime.db.read() as session:
        await get_project(session, user_id, project_id)
    its_files = and_(File.user_id == user_id, File.project_id == project_id)
    while not await _delete_without(its_files, runtime, project_id):
        await files.delete_with_contents(runtime, its_files)


async def _delete_without(its_files: ColumnElement[bool], runtime: Runtime, project_id: uuid.UUID) -> bool:
    """False while it has files. One can come at any moment, and the database would only drop its row and
    leave its contents behind."""
    async with runtime.db.write() as session:
        project = await session.get(Project, project_id, with_for_update=True)  # nothing is added from here on
        if project is None:
            return True
        if await session.scalar(select(File.id).where(its_files).limit(1)):
            return False
        await session.delete(project)
        return True


async def _overviews(session: AsyncSession, which: ColumnElement[bool]) -> list[Overview]:
    # The chats a project shows: no temporary, archived or empty ones.
    shown = and_(
        Conversation.project_id == Project.id,
        Conversation.leaf_id.is_not(None),
        Conversation.archived_at.is_(None),
        ~Conversation.temporary,
    )
    chats = select(func.count(Conversation.id)).where(shown).scalar_subquery()
    newest = select(func.max(Conversation.updated_at)).where(shown).scalar_subquery()
    own_files = select(func.count(File.id)).where(File.project_id == Project.id).scalar_subquery()
    rows = await session.execute(select(Project, chats, own_files, newest).where(which))
    return [
        Overview(project, chats, files, max(project.updated_at, newest or project.updated_at))
        for project, chats, files, newest in rows
    ]
