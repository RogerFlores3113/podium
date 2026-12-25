"""What a tool is, whether it is built in or comes from an MCP server."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.models import Conversation, File
from app.providers.base import Image, Source
from app.runtime import Runtime
from app.services.user_settings import UserSettings

Rule = Literal["allow", "ask"]


@dataclass(frozen=True, slots=True)
class Heard:
    """What the model has read in this chat before a call."""

    from_elsewhere: bool = False  # some of it was written by neither the person nor the model
    text: str = ""  # without the model's own words


@dataclass(slots=True)
class ToolContext:
    """The call that is being made, for tools that need to know more than their input."""

    runtime: Runtime
    user_id: str
    chat_id: uuid.UUID
    message_id: uuid.UUID
    call_id: str
    progress: Callable[[str], None]  # a short line shown while the tool runs
    # Shows the call as one of another tool and gets the yes that one needs. Raises Declined.
    ask_for: Callable[["Tool"], Awaitable[None]]
    # Asks about this very call although the rule allows the tool, and tells the person why. Raises Declined.
    confirm: Callable[[str], Awaitable[None]]
    heard: Callable[[], Heard]


@dataclass(slots=True)
class ToolResult:
    text: str  # what the model reads
    images: list[Image] = field(default_factory=list)  # what the model sees
    sources: list[Source] = field(default_factory=list)
    files: list[File] = field(default_factory=list)  # that the tool made, kept with the chat
    data: dict | None = None  # for the interface only
    failed: bool = False


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    title: str  # what the person reads while it runs: "Searching the web"
    description: str
    schema: dict
    run: Callable[[ToolContext, dict], Awaitable[ToolResult]]
    rule: Rule = "allow"
    version: str = ""  # changes with the tool, so that a yes for a whole chat ends when it becomes another one
    server: dict | None = None  # {"id", "name"} of the MCP server it comes from
    allow_always: Callable[[], Awaitable[None]] | None = None  # saves "Always allow". None: not offered.


class Declined(Exception):
    """The person does not want this call."""


class ToolFailed(Exception):
    """A tool could not do its job. The text goes to the model, which can try something else."""


@dataclass(frozen=True, slots=True)
class ToolScope:
    """What decides which tools a reply can use."""

    runtime: Runtime
    me: Identity
    chat: Conversation
    web: bool  # the person wants web search, and the provider does not do it by itself
    memory: bool
    off: frozenset[str]  # names of tools, and "mcp:<server id>", that are switched off
    settings: UserSettings


ToolSource = Callable[[ToolScope, AsyncSession], Awaitable[list[Tool]]]
