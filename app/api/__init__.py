"""The HTTP API under /api. One module per area."""

from fastapi import APIRouter

from app.api import (
    chats,
    connections,
    dictation,
    files,
    mcp,
    memories,
    modules,
    projects,
    prompts,
    runs,
    session,
    settings,
    share,
    skills,
    tools,
    transfer,
    usage,
)

AREAS = [
    session,
    settings,
    connections,
    runs,
    chats,
    files,
    dictation,
    projects,
    prompts,
    skills,
    memories,
    tools,
    share,
    mcp,
    transfer,
    usage,
    modules,
]

router = APIRouter(prefix="/api")
for area in AREAS:
    router.include_router(area.router)
