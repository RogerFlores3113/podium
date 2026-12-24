"""What every provider adapter takes in and gives out.

An adapter translates between these types and one wire protocol. It never touches the database,
and it knows nothing about chats, tools or people. The rest of Podium knows nothing about wire formats.
"""

import base64
import math
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import httpx2
from pydantic import BaseModel

Protocols = Literal["openai-chat", "openai-responses", "anthropic", "gemini", "ollama"]

# ---- models ----


class Reasoning(BaseModel):
    """How a model's thinking can be set. No efforts means: on or off is all there is."""

    efforts: list[str] = []  # in rising order, for example ["low", "medium", "high"]
    default: str | None = None
    can_turn_off: bool = False


class Price(BaseModel):
    """Dollars per million tokens."""

    input: float
    output: float
    cached: float | None = None
    cache_write: float | None = None


class ModelInfo(BaseModel):
    """What is known about a model. None means nobody said, so nothing is ruled out."""

    id: str
    name: str = ""
    kind: Literal["chat", "embedding", "image", "transcription", "other"] = "chat"
    context: int | None = None
    max_output: int | None = None
    images: bool | None = None  # reads pictures
    pdfs: bool | None = None  # reads PDFs without help
    tools: bool | None = None
    reasoning: Reasoning | None = None
    web_search: bool = False  # the provider can search the web by itself
    transcribes: bool | None = None  # writes down recordings, although it is for something else
    price: Price | None = None
    released: str | None = None  # 2026-12-24
    ends: str | None = None  # the day the provider stops serving it
    loaded: bool | None = None  # local runtimes: already in memory
    size: int | None = None  # local runtimes: bytes on disk
    note: str = ""  # one plain sentence when something about it needs saying


# ---- a request ----


@dataclass(frozen=True, slots=True)
class Text:
    text: str


@dataclass(frozen=True, slots=True)
class Image:
    data: bytes
    mime: str


@dataclass(frozen=True, slots=True)
class Pdf:
    """`text` is for models that cannot read the file itself."""

    data: bytes
    name: str
    text: str


Block = Text | Image | Pdf


def data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def framed(name: str, text: str) -> str:
    """The text of a file, between marks that do not stand in it. Else it could end them and speak for the person."""
    mark, inside = "file", f"{name}{text}".lower()
    while f"</{mark}" in inside:
        mark += "-text"
    return f'<{mark} name="{name}">\n{text}\n</{mark}>'


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    call_id: str
    name: str
    blocks: list[Block]
    failed: bool = False


@dataclass(slots=True)
class Step:
    """One answer of the model within a reply, and what its tool calls gave back."""

    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    outcomes: list[ToolOutcome] = field(default_factory=list)
    replay: Any = None  # what this adapter put in Done, when the same model is asked again. Else None.


@dataclass(slots=True)
class UserTurn:
    blocks: list[Block]


@dataclass(slots=True)
class ReplyTurn:
    steps: list[Step]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    schema: dict


@dataclass(slots=True)
class Request:
    """Adapters send only what is set here. Most refusals come from fields a client adds to be safe."""

    model: ModelInfo
    system: str
    turns: list[UserTurn | ReplyTurn]
    tools: list[ToolSpec] = field(default_factory=list)
    effort: str | None = None  # None: the model's own default. "none": off.
    max_output: int | None = None
    web_search: bool = False
    params: dict = field(default_factory=dict)  # what the person set by hand, for example temperature
    cache_key: str = ""  # the same for every request of one chat


@dataclass(frozen=True, slots=True)
class Target:
    """Where to send requests, and as whom."""

    id: str
    name: str
    preset: str
    protocol: Protocols
    base_url: str
    key: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    quirks: dict[str, list[str]] = field(default_factory=dict)  # per model: fields it refused before


# ---- a reply ----


@dataclass(frozen=True, slots=True)
class TextDelta:
    text: str


@dataclass(frozen=True, slots=True)
class ReasoningDelta:
    text: str
    block: int = 0  # a new number starts a new paragraph


@dataclass(frozen=True, slots=True)
class ToolCallStarted:
    """The model began to write a call. Its arguments follow in ToolCallReady."""

    id: str
    name: str


@dataclass(frozen=True, slots=True)
class ToolCallReady:
    """A complete call. `broken` holds the raw text when the arguments are not a JSON object."""

    id: str
    name: str
    input: dict
    broken: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderSearch:
    """The provider searched the web by itself. Sent again with done=True when it finished."""

    id: str
    query: str
    done: bool = False


@dataclass(frozen=True, slots=True)
class Source:
    url: str
    title: str = ""


@dataclass(frozen=True, slots=True)
class Sources:
    items: list[Source]


@dataclass(frozen=True, slots=True)
class ImageMade:
    data: bytes
    mime: str


@dataclass(frozen=True, slots=True)
class Usage:
    """Totals of this one request. `input` includes what came from the cache. A later one replaces it."""

    input: int = 0
    output: int = 0  # includes reasoning
    cached: int = 0
    cache_write: int = 0
    reasoning: int = 0
    cost: float | None = None  # dollars, only when the provider says so itself


def amount(value: Any) -> int | float | None:
    """A number that can be added to others. No answer may be lost, and no sum be spoiled, over anything else."""
    is_one = isinstance(value, int | float) and not isinstance(value, bool)
    return value if is_one and 0 <= value < math.inf else None


def told_cost(usage: dict) -> float | None:
    """What the provider itself says that the answer cost, in dollars."""
    cost = usage.get("cost")
    if isinstance(cost, dict):  # Perplexity names the parts of it as well
        cost = cost.get("total_cost")
    ticks = amount(usage.get("cost_in_usd_ticks"))
    if cost is None and ticks is not None:  # xAI
        cost = ticks / 10_000_000_000
    return amount(cost)


@dataclass(frozen=True, slots=True)
class Learned:
    """The model refused a field and answered without it. Remembered as a quirk, so it is not sent again."""

    quirk: str


DoneReason = Literal["stop", "tools", "length", "refusal", "filtered", "pause"]


@dataclass(frozen=True, slots=True)
class Done:
    """Always the last event. A stream that ends any other way raises ProviderError("interrupted").

    `replay` is this answer as the provider wants to see it again: signatures, encrypted reasoning,
    unknown keys. It must survive JSON.
    """

    reason: DoneReason
    replay: Any = None


Event = (
    TextDelta
    | ReasoningDelta
    | ToolCallStarted
    | ToolCallReady
    | ProviderSearch
    | Sources
    | ImageMade
    | Usage
    | Learned
    | Done
)

# ---- pictures and recordings ----

Shape = Literal["square", "wide", "tall"]
RATIOS = {"square": "1:1", "wide": "3:2", "tall": "2:3"}  # what most providers call them


@dataclass(frozen=True, slots=True)
class Drawing:
    """A picture to make. What is `given` is changed, or shows how it should look."""

    model: ModelInfo
    prompt: str
    shape: Shape | None = None  # None: what the model finds best
    given: list[Image] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class Drawn:
    images: list[Image]  # at least one
    usage: Usage = Usage()


@dataclass(frozen=True, slots=True)
class Recording:
    data: bytes
    mime: str


@dataclass(frozen=True, slots=True)
class WrittenDown:
    text: str  # empty when nobody spoke
    usage: Usage = Usage()


# ---- failures ----

ErrorKind = Literal[
    "bad_key",
    "no_permission",
    "no_credit",
    "rate_limit",
    "unknown_model",
    "context_too_long",
    "unsupported_parameter",
    "invalid_request",
    "overloaded",
    "loading",
    "not_running",
    "network",
    "interrupted",
    "bad_response",
]


class ProviderError(Exception):
    """`message` is a plain sentence for the person. `detail` is the provider's own text."""

    def __init__(
        self,
        kind: ErrorKind,
        message: str,
        detail: str = "",
        *,
        status: int | None = None,
        retry_after: float | None = None,
        param: str | None = None,
    ):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.detail = detail
        self.status = status
        self.retry_after = retry_after
        self.param = param

    def as_dict(self) -> dict:
        known = {"kind": self.kind, "message": self.message, "detail": self.detail}
        return known | ({"retry_after": self.retry_after} if self.retry_after is not None else {})


class Adapter(Protocol):
    def stream(self, http: httpx2.AsyncClient, target: Target, request: Request) -> AsyncIterator[Event]:
        """One answer. Closing the iterator early ends the request at the provider."""
        ...

    async def models(self, http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
        """What this account or runtime offers right now. A wrong key raises, also where the list is public."""
        ...

    async def embed(self, http: httpx2.AsyncClient, target: Target, model: str, texts: list[str]) -> list[list[float]]:
        """One vector per text, in the same order."""
        ...

    async def draw(self, http: httpx2.AsyncClient, target: Target, drawing: Drawing) -> Drawn:
        """The picture, made by a model of the kind "image"."""
        ...

    async def transcribe(
        self, http: httpx2.AsyncClient, target: Target, model: str, recording: Recording
    ) -> WrittenDown:
        """What is said in it, in the language it is said in."""
        ...
