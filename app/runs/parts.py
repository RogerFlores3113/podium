"""What messages are made of, and the frames that carry them to the browser."""

import math
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.models import Message


class TextPart(BaseModel):
    type: Literal["text"] = "text"
    text: str
    step: int = 0


class ReasoningPart(BaseModel):
    type: Literal["reasoning"] = "reasoning"
    text: str
    ms: int | None = None  # how long it took, once it is over
    step: int = 0


class ToolSource(BaseModel):
    id: str
    name: str


class Link(BaseModel):
    url: str
    title: str = ""


class FilePart(BaseModel):
    type: Literal["file"] = "file"
    file_id: uuid.UUID
    name: str = ""
    mime: str = ""
    kind: str = "other"  # image | pdf | text | audio | other
    size: int = 0


ToolStatus = Literal["pending", "approval", "running", "done", "error", "denied", "stopped"]


class ToolPart(BaseModel):
    """`output` is exactly what the model read. `data` is for the interface only."""

    type: Literal["tool"] = "tool"
    id: str
    name: str
    title: str = ""
    server: ToolSource | None = None
    input: dict = {}
    status: ToolStatus = "pending"
    can_allow_always: bool = False
    why: str = ""  # the person is asked although the rule allows the tool
    progress: str | None = None
    output: str | None = None
    data: dict | None = None
    files: list[FilePart] = []  # that the tool made
    sources: list[Link] = []
    ms: int | None = None
    step: int = 0


class QuotePart(BaseModel):
    """A passage the person selected and replies to."""

    type: Literal["quote"] = "quote"
    text: str
    message_id: uuid.UUID | None = None


class SkillPart(BaseModel):
    """A skill the person picked with /name. Its instructions go along with the message."""

    type: Literal["skill"] = "skill"
    name: str


class SearchPart(BaseModel):
    """A web search the provider ran by itself."""

    type: Literal["search"] = "search"
    id: str
    query: str = ""
    status: Literal["running", "done"] = "running"
    step: int = 0


class SourcesPart(BaseModel):
    """Pages the provider's own search used."""

    type: Literal["sources"] = "sources"
    items: list[Link]


class NoticePart(BaseModel):
    """Something Podium itself has to say about the reply."""

    type: Literal["notice"] = "notice"
    kind: str
    text: str


Part = Annotated[
    TextPart | ReasoningPart | ToolPart | FilePart | QuotePart | SkillPart | SearchPart | SourcesPart | NoticePart,
    Field(discriminator="type"),
]
UserPart = Annotated[TextPart | FilePart | QuotePart | SkillPart, Field(discriminator="type")]
_ANY_PART = TypeAdapter(Part)


def file_ids(parts: list[dict]) -> list[uuid.UUID]:
    """Every file these parts show: what a person added and what a tool made."""
    shown = [about for part in parts for about in (part, *(part.get("files") or []))]
    return [uuid.UUID(str(about["file_id"])) for about in shown if about.get("file_id")]


def complete(part: dict) -> dict:
    """The same part with all its fields. Whoever reads a message can count on them being there."""
    return _ANY_PART.validate_python(part).model_dump(mode="json")


def storable(value: Any) -> Any:
    """The same value without what some step of the way refuses: half characters (UTF-8), the character zero
    (Postgres) and numbers that are none (JSON). Models, tools and pages send all of them."""
    match value:
        case str():
            whole = value.replace("\x00", "").encode("utf-16-le", "surrogatepass")
            return whole.decode("utf-16-le", "replace")  # two halves that stand together become one character
        case float() if not math.isfinite(value):
            return None
        case dict():
            return {storable(name): storable(inner) for name, inner in value.items()}
        case list():
            return [storable(inner) for inner in value]
    return value


def settled(parts: list[dict]) -> list[dict]:
    """The parts of a reply that is over. A tool call that was still waiting or running did not end."""
    return [
        part | {"status": "stopped", "progress": None}
        if part["type"] == "tool" and part["status"] in ("pending", "approval", "running")
        else part
        for part in parts
    ]


class ModelUsed(BaseModel):
    """Kept with the reply, so it stays labelled after the connection is gone."""

    connection_id: uuid.UUID | None = None
    connection: str = ""
    id: str
    name: str = ""
    effort: str | None = None


class UsageOut(BaseModel):
    input: int = 0
    output: int = 0
    cached: int = 0
    reasoning: int = 0
    context: int = 0  # tokens the model held at the end: what the next message adds to
    cost: float | None = None  # dollars, an estimate from list prices unless the provider said so
    ttft_ms: int | None = None
    ms: int | None = None
    tps: float | None = None


class ErrorOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    kind: str
    message: str
    detail: str = ""
    retry_after: float | None = None


MessageStatus = Literal["running", "complete", "stopped", "error", "interrupted"]


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True, protected_namespaces=())

    id: uuid.UUID
    parent_id: uuid.UUID | None
    role: Literal["user", "assistant"]
    status: MessageStatus
    parts: list[Part]
    model: ModelUsed | None
    usage: UsageOut | None
    error: ErrorOut | None
    created_at: datetime
    finished_at: datetime | None


def message_out(message: Message) -> dict:
    """The same shape as MessageOut without checking it again. Rows were checked when written."""
    return {
        "id": str(message.id),
        "parent_id": str(message.parent_id) if message.parent_id else None,
        "role": message.role,
        "status": message.status,
        "parts": message.parts,
        "model": message.model,
        "usage": message.usage,
        "error": message.error,
        "created_at": message.created_at.isoformat(),
        "finished_at": message.finished_at.isoformat() if message.finished_at else None,
    }


def plain_text(parts: list[dict]) -> str:
    """What search, copying and titles see."""
    return "\n\n".join(part["text"] for part in parts if part["type"] == "text" and part["text"])


# ---- frames: one JSON object per server-sent event ----


class SnapshotFrame(BaseModel):
    """Always the first frame: the chat and its running messages as they are now."""

    type: Literal["snapshot"] = "snapshot"
    run_id: uuid.UUID
    chat_id: uuid.UUID
    title: str | None
    messages: list[MessageOut]


class PartFrame(BaseModel):
    """A new part, or a new version of one."""

    type: Literal["part"] = "part"
    id: uuid.UUID
    index: int
    part: Part


class TextFrame(BaseModel):
    """Text to add at the end of a text or reasoning part."""

    type: Literal["text"] = "text"
    id: uuid.UUID
    index: int
    text: str


class MessageFrame(BaseModel):
    """A message that is finished, complete."""

    type: Literal["message"] = "message"
    message: MessageOut


class TitleFrame(BaseModel):
    type: Literal["title"] = "title"
    chat_id: uuid.UUID
    title: str


class EndFrame(BaseModel):
    """Nothing follows. A stream that stops without it was cut off: connect again."""

    type: Literal["end"] = "end"


Frame = Annotated[
    SnapshotFrame | PartFrame | TextFrame | MessageFrame | TitleFrame | EndFrame, Field(discriminator="type")
]
