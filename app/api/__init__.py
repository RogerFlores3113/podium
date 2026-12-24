"""The HTTP API under /api. One module per area."""

from fastapi import APIRouter

from app.api import (
    chats,
    connections,
    files,
    mcp,
    memories,
    projects,
    prompts,
    runs,
    session,
    settings,
    share,
    skills,
    tools,
    transfer,
)

AREAS = [
    session,
    settings,
    connections,
    runs,
    chats,
    files,
    projects,
    prompts,
    skills,
    memories,
    tools,
    share,
    mcp,
    transfer,
]

router = APIRouter(prefix="/api")
for area in AREAS:
    router.include_router(area.router)
