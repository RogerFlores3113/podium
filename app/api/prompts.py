"""Text to reuse."""

import uuid
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from app.api.deps import App, Me
from app.services import prompts

router = APIRouter(tags=["prompts"])


class PromptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    content: str  # with its placeholders, like {{topic}}: the interface asks for them
    created_at: datetime
    updated_at: datetime


class NewPrompt(BaseModel):
    name: str  # small letters, digits and single hyphens
    content: str


class PromptChanges(BaseModel):
    """Only the fields that are sent are changed."""

    name: str | None = None
    content: str | None = None


@router.get("/prompts")
async def list_prompts(app: App, me: Me) -> list[PromptOut]:
    async with app.db.read() as session:
        return await prompts.listed(session, me.user_id)


@router.post("/prompts")
async def add_prompt(body: NewPrompt, app: App, me: Me) -> PromptOut:
    async with app.db.write() as session:
        return await prompts.add(session, me.user_id, body.name, body.content)


@router.patch("/prompts/{prompt_id}")
async def change_prompt(prompt_id: uuid.UUID, body: PromptChanges, app: App, me: Me) -> PromptOut:
    async with app.db.write() as session:
        return await prompts.change(session, me.user_id, prompt_id, body.model_dump(exclude_none=True))


@router.delete("/prompts/{prompt_id}", status_code=204)
async def delete_prompt(prompt_id: uuid.UUID, app: App, me: Me) -> None:
    async with app.db.write() as session:
        await session.delete(await prompts.get_prompt(session, me.user_id, prompt_id))
