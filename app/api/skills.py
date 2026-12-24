"""Instructions the model loads by itself when they fit."""

import uuid
from datetime import datetime

from fastapi import APIRouter, UploadFile
from pydantic import BaseModel, ConfigDict

from app.api.deps import App, Me
from app.errors import Problem
from app.services import skills
from app.services.skills import Folder

router = APIRouter(tags=["skills"])


class SkillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str  # says when to use it: this is all a model sees before it asks for more
    enabled: bool
    created_at: datetime
    updated_at: datetime


class WholeSkill(SkillOut):
    body: str  # the instructions
    files: dict[str, str]  # the other text files of its folder, by path


class NewSkill(BaseModel):
    name: str  # small letters, digits and single hyphens
    description: str
    body: str
    files: dict[str, str] = {}


class SkillChanges(BaseModel):
    """Only the fields that are sent are changed."""

    name: str | None = None
    description: str | None = None
    body: str | None = None
    files: dict[str, str] | None = None  # all of them
    enabled: bool | None = None


class Imported(BaseModel):
    skills: list[SkillOut]
    notes: list[str]  # sentences for the person: what was left out, replaced or needs care


@router.get("/skills")
async def list_skills(app: App, me: Me) -> list[SkillOut]:
    async with app.db.read() as session:
        return await skills.listed(session, me.user_id)


@router.get("/skills/{skill_id}")
async def get_skill(skill_id: uuid.UUID, app: App, me: Me) -> WholeSkill:
    async with app.db.read() as session:
        return await skills.get_skill(session, me.user_id, skill_id)


@router.post("/skills")
async def add_skill(body: NewSkill, app: App, me: Me) -> WholeSkill:
    async with app.db.write() as session:
        return await skills.add(session, me.user_id, Folder(**body.model_dump()))


@router.post("/skills/import")
async def import_skills(file: UploadFile, app: App, me: Me) -> Imported:
    """Takes a SKILL.md, or a .zip or .skill archive with one or several skills. Same names are replaced."""
    data = await file.read(skills.LARGEST_UPLOAD + 1)
    if len(data) > skills.LARGEST_UPLOAD:
        limit = f"{skills.LARGEST_UPLOAD // 1_000_000} MB"
        raise Problem(413, "too_large", f"This file is larger than {limit}, more than Podium takes for skills.")
    kept, notes = await skills.import_upload(app, me.user_id, file.filename or "", data)
    return Imported(skills=[SkillOut.model_validate(skill) for skill in kept], notes=notes)


@router.patch("/skills/{skill_id}")
async def change_skill(skill_id: uuid.UUID, body: SkillChanges, app: App, me: Me) -> WholeSkill:
    async with app.db.write() as session:
        return await skills.change(session, me.user_id, skill_id, body.model_dump(exclude_none=True))


@router.delete("/skills/{skill_id}", status_code=204)
async def delete_skill(skill_id: uuid.UUID, app: App, me: Me) -> None:
    async with app.db.write() as session:
        await session.delete(await skills.get_skill(session, me.user_id, skill_id))
