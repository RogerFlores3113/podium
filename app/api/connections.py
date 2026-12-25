"""Where models come from: providers with a key, runtimes on this computer, any address."""

import asyncio
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import App, Me
from app.auth import GUEST
from app.config import settings
from app.models import Connection
from app.providers import discovery
from app.providers.base import ModelInfo, Protocols
from app.providers.http import is_local
from app.providers.presets import PRESETS
from app.services import connections

router = APIRouter(tags=["models"])


class PresetOut(BaseModel):
    """A provider or runtime Podium knows, so that only the key is left to enter."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    protocol: Protocols
    base_url: str  # empty when only the person knows it
    address_example: str = ""
    local: bool  # runs on this computer or network
    key: Literal["needed", "optional"]
    key_url: str = ""  # the page where a key is made
    key_prefixes: list[str] = []  # recognise the provider from a pasted key, longest first
    key_env: list[str] = []


class Refusal(BaseModel):
    kind: str
    message: str
    detail: str = ""


class ConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    preset: str
    protocol: Protocols
    base_url: str
    local: bool
    has_key: bool
    key_hint: str  # the last characters of the key
    key_env: str | None
    header_names: list[str]
    options: dict
    models: list[ModelInfo]
    models_at: datetime | None
    enabled: bool
    last_error: Refusal | None  # why the last look at the model list failed. The list before it stays.


class NewConnection(BaseModel):
    """A preset with a key is enough. "custom" needs an address."""

    preset: str = "custom"
    name: str | None = Field(None, max_length=100)
    protocol: Protocols | None = None
    base_url: str | None = Field(None, max_length=1000)
    key: str | None = None
    key_env: str | None = Field(None, max_length=100)  # read the key from this variable every time, never store it
    headers: dict[str, str] = {}
    options: dict = {}
    save_anyway: bool = False  # the check failed, but the person knows better


class ConnectionChanges(BaseModel):
    """Only the fields that are sent are changed. A new address needs the key again."""

    name: str | None = Field(None, min_length=1, max_length=100)
    protocol: Protocols | None = None
    base_url: str | None = Field(None, max_length=1000)
    key: str | None = None
    key_env: str | None = Field(None, max_length=100)
    headers: dict[str, str] | None = None
    options: dict | None = None  # `extra_models`: ids the provider does not list
    enabled: bool | None = None
    position: int | None = Field(None, ge=-1_000_000, le=1_000_000)
    save_anyway: bool = False


class Detected(BaseModel):
    """Something that can be used at once: a key in the environment, or a runtime that answers."""

    model_config = ConfigDict(from_attributes=True)

    preset: str
    name: str
    base_url: str
    key_env: str | None
    models: int | None  # how many it has, where that is known


class ModelToLoad(BaseModel):
    model_id: str


# Hundreds of models with a dozen fields each: what is not known is left out of the answer.
# The mark tells frontend/scripts/types.mjs that these fields can be missing.
WITHOUT_EMPTY = {"response_model_exclude_none": True, "openapi_extra": {"x-without-empty": True}}


@router.get("/presets")
async def presets(me: Me) -> list[PresetOut]:
    return [preset for preset in PRESETS.values() if not (settings.hosted and preset.local)]


@router.get("/connections", **WITHOUT_EMPTY)
async def list_all(app: App, me: Me) -> list[ConnectionOut]:
    async with app.db.read() as session:
        mine = await connections.list_connections(session, me.user_id)
    return await asyncio.gather(*map(_out, mine))


@router.get("/connections/detect")
async def detect(app: App, me: Me) -> list[Detected]:
    """What this computer has to offer and is not connected yet. Empty when hosted."""
    async with app.db.read() as session:
        mine = await connections.list_connections(session, me.user_id)
    return await discovery.detect(app.http, [(connection.preset, connection.base_url) for connection in mine])


@router.post("/connections", status_code=201, **WITHOUT_EMPTY)
async def add(body: NewConnection, app: App, me: Me) -> ConnectionOut:
    """Asks the provider for its models first. When that fails, nothing is saved and the answer says why."""
    return await _out(await connections.create(app, me, _sent(body), body.save_anyway))


@router.patch("/connections/{connection_id}", **WITHOUT_EMPTY)
async def change(connection_id: uuid.UUID, body: ConnectionChanges, app: App, me: Me) -> ConnectionOut:
    return await _out(await connections.change(app, me, connection_id, _sent(body), body.save_anyway))


@router.delete("/connections/{connection_id}", status_code=204)
async def remove(connection_id: uuid.UUID, app: App, me: Me) -> None:
    await connections.remove(app, me, connection_id)


@router.post("/connections/{connection_id}/refresh", **WITHOUT_EMPTY)
async def refresh(connection_id: uuid.UUID, app: App, me: Me) -> ConnectionOut:
    """Ask for the model list again. A failure is stored as last_error and keeps the old list."""
    return await _out(await connections.refresh(app, me, connection_id))


@router.post("/connections/{connection_id}/load", status_code=204)
async def load(connection_id: uuid.UUID, body: ModelToLoad, app: App, me: Me) -> None:
    """Get a local model into memory before the first message. Does nothing for other providers."""
    await connections.load(app, me, connection_id, body.model_id)


def _sent(body: NewConnection | ConnectionChanges) -> dict:
    return body.model_dump(exclude_unset=True, exclude={"save_anyway"})


async def _out(connection: Connection) -> ConnectionOut:
    is_lent = connection.user_id.startswith(GUEST)  # guests chat on a key of the server
    return ConnectionOut(
        id=connection.id,
        name=connection.name,
        preset=connection.preset,
        protocol=connection.protocol,
        base_url=connection.base_url,
        local=is_local(connection.base_url),
        has_key=not is_lent and bool(connection.key_cipher or connection.key_env),
        key_hint=connection.key_hint,
        key_env=None if is_lent else connection.key_env,
        header_names=await connections.header_names(connection),
        options=connection.options,
        models=connections.models_of(connection),
        models_at=connection.models_at,
        enabled=connection.enabled,
        last_error=connection.last_error,
    )
