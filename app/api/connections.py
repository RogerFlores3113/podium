"""Where models come from: providers with a key, runtimes on this computer, any address."""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import App, Me
from app.providers.base import ModelInfo, Protocols

router = APIRouter(tags=["models"])


class PresetOut(BaseModel):
    """A provider or runtime Podium knows, so that only the key is left to enter."""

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
    key_env: str | None = None  # read the key from this variable every time, instead of storing it
    headers: dict[str, str] = {}
    options: dict = {}
    save_anyway: bool = False  # the check failed, but the person knows better


class ConnectionChanges(BaseModel):
    """Only the fields that are sent are changed. A new address needs the key again."""

    name: str | None = Field(None, min_length=1, max_length=100)
    protocol: Protocols | None = None
    base_url: str | None = Field(None, max_length=1000)
    key: str | None = None
    key_env: str | None = None
    headers: dict[str, str] | None = None
    options: dict | None = None  # `extra_models`: ids the provider does not list
    enabled: bool | None = None
    position: int | None = None
    save_anyway: bool = False


class Detected(BaseModel):
    """Something that can be used at once: a key in the environment, or a runtime that answers."""

    preset: str
    name: str
    base_url: str
    key_env: str | None
    models: int | None  # how many it has, where that is known


class ModelToLoad(BaseModel):
    model_id: str


@router.get("/presets")
async def presets(me: Me) -> list[PresetOut]:
    raise NotImplementedError


@router.get("/connections")
async def list_all(app: App, me: Me) -> list[ConnectionOut]:
    raise NotImplementedError


@router.get("/connections/detect")
async def detect(app: App, me: Me) -> list[Detected]:
    """What this computer has to offer and is not connected yet. Empty when hosted."""
    raise NotImplementedError


@router.post("/connections", status_code=201)
async def add(body: NewConnection, app: App, me: Me) -> ConnectionOut:
    """Asks the provider for its models first. When that fails, nothing is saved and the answer says why."""
    raise NotImplementedError


@router.patch("/connections/{connection_id}")
async def change(connection_id: uuid.UUID, body: ConnectionChanges, app: App, me: Me) -> ConnectionOut:
    raise NotImplementedError


@router.delete("/connections/{connection_id}", status_code=204)
async def remove(connection_id: uuid.UUID, app: App, me: Me) -> None:
    raise NotImplementedError


@router.post("/connections/{connection_id}/refresh")
async def refresh(connection_id: uuid.UUID, app: App, me: Me) -> ConnectionOut:
    """Ask for the model list again. A failure is stored as last_error and keeps the old list."""
    raise NotImplementedError


@router.post("/connections/{connection_id}/load", status_code=204)
async def load(connection_id: uuid.UUID, body: ModelToLoad, app: App, me: Me) -> None:
    """Get a local model into memory before the first message. Does nothing for other providers."""
    raise NotImplementedError
