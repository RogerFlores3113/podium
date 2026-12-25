"""What a person chose. Stored as one JSON value, so a new setting needs no migration."""

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import bindparam, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User


class ModelRef(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    connection_id: uuid.UUID
    model_id: str


class Share(BaseModel):
    """What other apps can use."""

    on: bool = False  # the address /mcp. `podium mcp` works either way
    tools: list[str] | None = None  # None: the person has not decided, so whatever costs nothing


class UserSettings(BaseModel):
    """Every default is what a new person gets."""

    about: str = ""  # who the person is
    instructions: str = ""  # how they want answers
    default_model: ModelRef | None = None  # None: the one used last
    helper_model: ModelRef | None = None  # names chats and finds memories. None: the chat's own model
    embedding_model: ModelRef | None = None  # search by meaning. None: search by words only
    image_model: ModelRef | None = None  # makes pictures in any chat. None: nobody does
    transcription_model: ModelRef | None = None  # writes down what is dictated. None: no dictation
    name_chats: Literal["model", "first_words"] = "model"
    memory: bool = True  # tell the model what is remembered, and let it save more
    memory_from_chats: bool = False  # also read finished chats for things worth remembering
    past_chats: bool = True  # let the model search earlier chats
    search_engine: str = "auto"
    tool_rules: dict[str, Literal["allow", "ask", "off"]] = {}  # built-in tools, where not the default
    share: Share = Share()
    ui: dict[str, Any] = {}  # the interface's own: theme, text size, shortcuts, switched-off modules


STORED = select(User.settings).where(User.clerk_id == bindparam("user"))


async def load(session: AsyncSession, user_id: str) -> UserSettings:
    """Values an older or newer Podium stored and this one cannot read fall back to the default."""
    stored = await session.scalar(STORED, {"user": user_id}) or {}
    known = {name: value for name, value in stored.items() if name in UserSettings.model_fields}
    if isinstance(rules := known.get("tool_rules"), dict):  # a tool that is off stays off, whatever another one says
        known["tool_rules"] = {tool: rule for tool, rule in rules.items() if _is_valid("tool_rules", {tool: rule})}
    readable = {name: value for name, value in known.items() if _is_valid(name, value)}
    return UserSettings(**readable)


def _is_valid(name: str, value: Any) -> bool:
    try:
        UserSettings(**{name: value})
    except ValueError:
        return False
    return True


async def change(session: AsyncSession, user_id: str, changes: dict) -> UserSettings:
    """Set the given values and keep the rest. Inside `ui`, too; null there removes a key."""
    # Two windows can do this at the same time. The second one has to see what the first one wrote.
    await session.execute(select(User.clerk_id).where(User.clerk_id == user_id).with_for_update())
    current = (await load(session, user_id)).model_dump(mode="json")
    ui = current["ui"] | changes.get("ui", {})
    merged = current | changes | {"ui": {key: value for key, value in ui.items() if value is not None}}
    settings = UserSettings(**merged)
    await session.execute(
        update(User).where(User.clerk_id == user_id).values(settings=settings.model_dump(mode="json"))
    )
    return settings


async def forget_connection(session: AsyncSession, user_id: str, connection_id: uuid.UUID) -> None:
    """Models that were chosen for something go with their connection."""
    chosen = {name: value for name, value in await load(session, user_id) if isinstance(value, ModelRef)}
    gone = {name: None for name, ref in chosen.items() if ref.connection_id == connection_id}
    if gone:
        await change(session, user_id, gone)
