"""What Podium remembers about a person."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import delete

from app.api.deps import App, Me
from app.models import Memory
from app.services import memories
from app.services.memories import Category

router = APIRouter(tags=["memories"])


class MemoryOut(BaseModel):
    id: uuid.UUID
    category: Category
    content: str
    waiting: bool  # came from another app, and is told to no model before it is accepted
    origin: str  # the name of that app, else empty
    chat_id: uuid.UUID | None  # where it was learned
    edited: bool  # written or changed by the person, so no model changes it
    created_at: datetime
    updated_at: datetime


class NewMemory(BaseModel):
    content: str
    category: Category = "fact"


class MemoryChanges(BaseModel):
    """Only the fields that are sent are changed."""

    content: str | None = None
    category: Category | None = None
    waiting: Literal[False] | None = None  # false accepts it


@router.get("/memories")
async def list_memories(app: App, me: Me, q: str = "") -> list[MemoryOut]:
    """Newest first. `q` keeps those that contain every typed word."""
    async with app.db.read() as session:
        return [_out(memory) for memory in await memories.listed(session, me.user_id, q)]


@router.post("/memories")
async def add_memory(body: NewMemory, app: App, me: Me) -> MemoryOut:
    async with app.db.write() as session:
        memory = await memories.write(session, me.user_id, body.content, body.category)
    return _out(memory)


@router.patch("/memories/{memory_id}")
async def change_memory(memory_id: uuid.UUID, body: MemoryChanges, app: App, me: Me) -> MemoryOut:
    changes = body.model_dump(exclude_none=True)
    async with app.db.write() as session:
        memory = await memories.change(session, me.user_id, memory_id, changes)
    return _out(memory)


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_memory(memory_id: uuid.UUID, app: App, me: Me) -> None:
    async with app.db.write() as session:
        await session.delete(await memories.get_memory(session, me.user_id, memory_id))


@router.delete("/memories", status_code=204)
async def delete_all_memories(app: App, me: Me) -> None:
    async with app.db.write() as session:
        await session.execute(delete(Memory).where(Memory.user_id == me.user_id))


def _out(memory: Memory) -> MemoryOut:
    return MemoryOut(
        id=memory.id,
        category=memory.category,
        content=memory.content,
        waiting=memories.is_waiting(memory),
        origin=memories.origin_of(memory),
        chat_id=memory.source_conversation_id,
        edited=memory.edited_by_user,
        created_at=memory.created_at,
        updated_at=memory.updated_at,
    )
