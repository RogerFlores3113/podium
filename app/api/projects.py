"""Projects: chats that share instructions and files."""

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints, model_validator

from app.api.deps import App, Me
from app.models import Project
from app.runs.parts import storable
from app.services import projects
from app.services.projects import Overview

router = APIRouter(tags=["projects"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ProjectOut(BaseModel):
    id: uuid.UUID
    name: str
    instructions: str
    settings: dict
    pinned_at: datetime | None
    chats: int  # how many it shows: no archived or temporary ones
    files: int
    created_at: datetime
    updated_at: datetime  # when something last happened in it, for sorting


class Sent(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def _without_what_cannot_be_kept(cls, sent: Any) -> Any:
        return storable(sent)


class NewProject(Sent):
    name: Name
    instructions: str = ""
    settings: dict = {}


class ProjectChanges(Sent):
    """Only the fields that are sent are changed."""

    name: Name | None = None
    instructions: str | None = None
    pinned: bool | None = None
    settings: dict | None = None  # merged into the project's settings


@router.get("/projects")
async def list_projects(app: App, me: Me) -> list[ProjectOut]:
    """Pinned ones first, then the ones used last."""
    async with app.db.read() as session:
        return [_out(overview) for overview in await projects.listed(session, me.user_id)]


@router.post("/projects")
async def add_project(body: NewProject, app: App, me: Me) -> ProjectOut:
    async with app.db.write() as session:
        project = Project(user_id=me.user_id, **body.model_dump())
        session.add(project)
    return _out(Overview(project, chats=0, files=0, updated_at=project.updated_at))


@router.patch("/projects/{project_id}")
async def change_project(project_id: uuid.UUID, body: ProjectChanges, app: App, me: Me) -> ProjectOut:
    async with app.db.write() as session:
        return _out(await projects.change(session, me.user_id, project_id, body.model_dump(exclude_none=True)))


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: uuid.UUID, app: App, me: Me) -> None:
    """Its chats stay and leave the project. Its files are deleted."""
    await projects.delete(app, me.user_id, project_id)


def _out(overview: Overview) -> ProjectOut:
    project = overview.project
    return ProjectOut(
        id=project.id,
        name=project.name,
        instructions=project.instructions,
        settings=project.settings,
        pinned_at=project.pinned_at,
        chats=overview.chats,
        files=overview.files,
        created_at=project.created_at,
        updated_at=overview.updated_at,
    )
