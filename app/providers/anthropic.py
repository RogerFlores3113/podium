"""Claude, over Anthropic's Messages API. Other servers speak it too, most of them in its older version.

Newer Claude models sign their thinking together with everything before it: the system prompt, the tools and
every earlier message. A signature that comes back in another conversation is refused. That is why each answer
is kept with a hash of what stood before it, and its thinking goes back only where that is still the same.
"""

import asyncio
import base64
import hashlib
import json
import re
from collections.abc import AsyncGenerator, Iterator
from contextlib import AsyncExitStack, aclosing, contextmanager
from dataclasses import replace
from functools import partial
from typing import Any

import httpx2

from app.providers.base import (
    Block,
    Done,
    Drawing,
    Drawn,
    Event,
    Image,
    ModelInfo,
    Pdf,
    ProviderError,
    ProviderSearch,
    Reasoning,
    ReasoningDelta,
    Recording,
    ReplyTurn,
    Request,
    Source,
    Sources,
    Step,
    Target,
    Text,
    TextDelta,
    ToolCallReady,
    ToolCallStarted,
    ToolOutcome,
    Usage,
    UserTurn,
    WrittenDown,
    framed,
)
from app.providers.http import (
    drain,
    get_json,
    interrupted,
    json_object,
    open_stream,
    read_events,
    refusal_in_stream,
    whole_answer,
    without_refused,
)
from app.providers.openai_chat import tool_schema

ANTHROPIC = "api.anthropic.com"
MAX_TOKENS = 16_000  # where nobody knows the limit of a model. The field has to be there.
PICTURE_BYTES = 7_500_000  # 10 MB in base64, the most Anthropic takes. One that is larger would block the whole chat.
BUDGET, LEAST_BUDGET = 16_000, 1_024  # tokens, for models that want a number instead of a level
LEVELS = ("low", "medium", "high", "xhigh", "max")
SAMPLING = {"temperature", "top_p", "top_k"}  # Anthropic refuses them for every model
CACHE = {"type": "ephemeral"}
WEB_SEARCH = {"type": "web_search_20250305", "name": "web_search"}  # the version every model knows
MOST_PAGES = 100  # of the list of models, against a server that always has one more
ALTERNATIVES = {"oneOf", "anyOf", "allOf"}  # refused on the outermost level of a tool's schema
OFF = {"claude-sonnet-5-5": "between_tools"}  # everywhere else it is "disabled"

# What a refusal calls a field, and what Podium calls it.
QUIRKS = {
    "thinking": "reasoning",
    "output_config": "reasoning",
    "effort": "reasoning",
    "tools": "tools",
    "image": "images",
    "cache_control": "cache_control",
}

THINKING = {"thinking", "redacted_thinking"}
SEARCHING = {"server_tool_use", "web_search_tool_result"}

REASONS = {"tool_use": "tools", "max_tokens": "length", "pause_turn": "pause", "refusal": "refusal"}  # else "stop"
REFUSED_FILE = re.compile(r"\.(image|pdf|document)\.source")  # a refusal gives the path of the block
REFUSED_TOOL = re.compile(r"\s*tools\.(\d+)\.")
SPOILED = {
    "model_context_window_exceeded": (
        "context_too_long",
        "This chat is now as long as the model can read. Start a new chat, or pick a model that can read more.",
    ),
    "schema_enforcement_failed": ("bad_response", "The model could not finish this answer. Try again."),
}


class Adapter:
    def stream(self, http: httpx2.AsyncClient, target: Target, request: Request) -> AsyncGenerator[Event]:
        return without_refused(
            target.quirks.get(request.model.id, ()),
            lambda left_out: _answer(http, target, request, left_out),
            lambda error: _quirk_of(error, request),
        )

    async def models(self, http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
        found, place = [], {}
        for _ in range(MOST_PAGES):
            page = await get_json(
                http, target, _url(target, "models"), headers=_headers(target), params={"limit": 1000} | place
            )
            page = page if isinstance(page, dict) else {}
            found += [_described(entry) for entry in page.get("data") or [] if _can_be_used(entry)]
            following = {"after_id": page.get("last_id")}
            if not page.get("has_more") or following == place:
                break
            place = following
        return found

    async def embed(self, http: httpx2.AsyncClient, target: Target, model: str, texts: list[str]) -> list[list[float]]:
        text = f"{target.name} has no embedding models. Pick one from another connection."
        raise ProviderError("invalid_request", text)

    async def draw(self, http: httpx2.AsyncClient, target: Target, drawing: Drawing) -> Drawn:
        text = f"{target.name} has no models that make pictures. Pick one from another connection."
        raise ProviderError("invalid_request", text)

    async def transcribe(
        self, http: httpx2.AsyncClient, target: Target, model: str, recording: Recording
    ) -> WrittenDown:
        text = f"{target.name} has no models that write down recordings. Pick one from another connection."
        raise ProviderError("invalid_request", text)


# ---- one request ----


async def _answer(
    http: httpx2.AsyncClient, target: Target, request: Request, left_out: frozenset[str]
) -> AsyncGenerator[Event]:
    send = partial(open_stream, http, target, _url(target, "messages"), headers=_headers(target))
    steps = [step for turn in request.turns if isinstance(turn, ReplyTurn) for step in turn.steps]
    alone = False
    prepare = partial(asyncio.to_thread, _prepare, target, request, left_out)  # a large PDF takes a while
    body, prefix = await prepare(_first_trusted(steps))
    async with AsyncExitStack() as stack:
        stack.enter_context(_in_plain_words(target, request))
        try:
            response = await stack.enter_async_context(send(body))
        except ProviderError as error:
            if not steps or not _refuses_thinking(error):
                raise
            alone = True
            body, prefix = await prepare(len(steps))
            response = await stack.enter_async_context(send(body))
        answer = _Answer(target)
        async with aclosing(_frames(response)) as frames:
            async for frame in frames:
                for event in answer.read(frame):
                    yield event
    for event in answer.finish(prefix, alone):
        yield event


def _first_trusted(steps: list[Step]) -> int:
    """The number of the first answer whose thinking may go back. What was refused once would be refused every time."""
    return max((number for number, step in enumerate(steps) if step.replay and step.replay["alone"]), default=0)


def _refuses_thinking(error: ProviderError) -> bool:
    """Whether thinking that goes back is the reason: its signature does not fit here, or cannot be read."""
    about_the_past = "signature" in error.detail or "cannot be modified" in error.detail
    return error.status == 400 and "thinking" in error.detail and about_the_past


@contextmanager
def _in_plain_words(target: Target, request: Request) -> Iterator[None]:
    """A refused file or tool would be refused with every later message too, so the person has to know which it is."""
    try:
        yield
    except ProviderError as error:
        if error.kind == "invalid_request" and (found := REFUSED_FILE.search(error.detail)):
            a_file, better = ("a picture", "a smaller one") if found[1] == "image" else ("a PDF", "another one")
            text = f"{target.name} did not accept {a_file} in this chat. "
            text += f"Go back to the message it belongs to, and send that again without it or with {better}."
        elif found := REFUSED_TOOL.match(error.detail):
            names = dict(enumerate(tool["name"] for tool in _tools(request)))
            tool = names.get(int(found[1]), "")
            text = f"{target.name} did not accept the tool {tool}. Switch it off for this chat, and try again."
        else:
            raise
        raise ProviderError(error.kind, text, error.detail, status=error.status) from error


def _url(target: Target, path: str) -> str:
    """Addresses for this protocol are given without the version, but people paste them with it."""
    return f"{target.base_url.rstrip('/').removesuffix('/v1')}/v1/{path}"


def _is_anthropic(target: Target) -> bool:
    return httpx2.URL(target.base_url).host == ANTHROPIC


def _headers(target: Target) -> httpx2.Headers:
    """A header the person set for this connection wins."""
    headers = httpx2.Headers({"anthropic-version": "2026-10-21" if _is_anthropic(target) else "2023-06-01"})
    if target.key:
        headers["x-api-key"] = target.key
    headers.update(target.headers)
    return headers


def _quirk_of(error: ProviderError, request: Request) -> str | None:
    """The refused field comes as a path, such as messages.0.content.1.image or output_config.effort."""
    first, *inner = words = re.split(r"\W+", error.param or "")
    if first == "tools" and inner:  # one odd tool must not cost the others
        return None
    return next((QUIRKS.get(word, word) for word in words if word in QUIRKS or word in request.params), None)


# ---- what goes out ----


def _prepare(target: Target, request: Request, left_out: frozenset[str], trusted: int) -> tuple[dict, str]:
    """The body, and the hash of everything the answer will stand behind."""
    tools = [] if "tools" in left_out else _tools(request)
    conversation = _conversation(request, tools, left_out, trusted)
    refused = left_out | SAMPLING if _is_anthropic(target) else left_out
    body = {"max_tokens": _max_tokens(request)}
    body |= {name: value for name, value in request.params.items() if name not in refused}
    body |= {"model": request.model.id, "stream": True, "messages": conversation.messages}
    if request.system:
        body["system"] = [{"type": "text", "text": request.system}]
    if tools:
        body["tools"] = tools
        if not request.tools and not request.web_search:
            body["tool_choice"] = {"type": "none"}
    if "reasoning" not in left_out:
        body |= _thinking(request, body["max_tokens"], by_default=_is_anthropic(target))
    if request.cache_key and "cache_control" not in left_out:
        _mark_for_cache(body)
    return body, conversation.prefix


def _max_tokens(request: Request) -> int:
    return min((limit for limit in (request.max_output, request.model.max_output) if limit), default=MAX_TOKENS)


def _tools(request: Request) -> list[dict]:
    """Sorted, so that the same tools are the same text to the cache.

    A chat with calls in it is refused when no tool is declared at all. Then the names of those calls are enough.
    """
    tools = [
        {"name": tool.name, "description": tool.description, "input_schema": _schema(tool.schema)}
        for tool in sorted(request.tools, key=lambda tool: tool.name)
    ]
    if request.web_search:
        tools.append(WEB_SEARCH)
    if tools:
        return tools
    replies = [turn for turn in request.turns if isinstance(turn, ReplyTurn)]
    called = {call.name for turn in replies for step in turn.steps for call in step.calls}
    return [{"name": name, "input_schema": {"type": "object"}} for name in sorted(called)]


def _schema(schema: dict) -> dict:
    return tool_schema(schema) if ALTERNATIVES & schema.keys() else schema


def _thinking(request: Request, max_tokens: int, by_default: bool) -> dict:
    """The fields that turn thinking on or off and say how much. Without `display` it would stay invisible."""
    known, effort = request.model.reasoning, request.effort
    if _wants_budget(request.model):
        budget = min(BUDGET, max_tokens // 2)
        if effort in (None, "none") or budget < LEAST_BUDGET:
            return {}
        return {"thinking": {"type": "enabled", "budget_tokens": budget}}
    if effort is None and not (known and by_default):
        return {}
    if effort == "none":
        if known is None or known.can_turn_off:
            return {"thinking": {"type": OFF.get(request.model.id, "disabled")}}
        effort = known.efforts[0]
    fields = {"thinking": {"type": "adaptive", "display": "summarized"}}
    if effort and (known is None or effort in known.efforts):
        fields["output_config"] = {"effort": effort}
    return fields


def _wants_budget(model: ModelInfo) -> bool:
    """Older models know no levels. They do not check either what came before their thinking."""
    return model.reasoning is not None and not model.reasoning.efforts


def _mark_for_cache(body: dict) -> None:
    """The second mark lets another chat reuse the system prompt and the tools."""
    body["cache_control"] = CACHE
    for block in body.get("system", []):
        block["cache_control"] = CACHE


class _Conversation:
    """The messages of a request, and a hash of everything the model reads before the next block."""

    def __init__(self, system: str, tools: list[dict]):
        self.messages: list[dict] = []
        self._hash = hashlib.sha256()
        self._include([system, tools])

    @property
    def prefix(self) -> str:
        return self._hash.hexdigest()

    def add(self, role: str, blocks: list[dict]) -> None:
        if not blocks:
            return
        if not self.messages or self.messages[-1]["role"] != role:
            self.messages.append({"role": role, "content": []})
        self.messages[-1]["content"] += blocks
        for block in blocks:
            self._include([role, block])

    def _include(self, value: list) -> None:
        self._hash.update(json.dumps(value, sort_keys=True).encode())


def _conversation(request: Request, tools: list[dict], left_out: frozenset[str], trusted: int) -> _Conversation:
    """Thinking goes back from the answer with the number `trusted` on, and only behind what it was made behind."""
    conversation = _Conversation(request.system, tools)
    sees = request.model.images is not False and "images" not in left_out
    reads_pdfs = bool(request.model.pdfs)
    number = 0
    for turn in request.turns:
        if isinstance(turn, UserTurn):
            conversation.add("user", _content(turn.blocks, sees, reads_pdfs))
            continue
        answers = _answers(turn, is_last=turn is request.turns[-1], searching=request.web_search)
        for step, blocks in zip(turn.steps, answers, strict=True):
            fits = step.replay and step.replay["prefix"] == conversation.prefix
            if number < trusted or not (fits or _wants_budget(request.model)):
                blocks = [block for block in blocks if block["type"] not in THINKING]
            conversation.add("assistant", blocks)
            conversation.add("user", [_result(outcome, sees, reads_pdfs) for outcome in step.outcomes])
            number += 1
    return conversation


def _answers(turn: ReplyTurn, is_last: bool, searching: bool) -> list[list[dict]]:
    """The answers of one reply, without what would be refused: a call that has no result, a search while
    searching is off, empty text, and thinking with nothing after it."""
    answers = [_blocks_of(step) for step in turn.steps]
    finished = {outcome.call_id for step in turn.steps for outcome in step.outcomes}
    finished |= {block["tool_use_id"] for blocks in answers for block in blocks if "tool_use_id" in block}
    if is_last:  # the provider goes on with a search that is still open at the end
        finished |= {block["id"] for block in answers[-1] if block["type"] == "server_tool_use"}

    def is_wanted(block: dict) -> bool:
        if block["type"] in SEARCHING and not searching:
            return False
        if block["type"] in ("tool_use", "server_tool_use"):
            return block["id"] in finished
        return block["type"] != "text" or bool(block["text"].strip())

    kept = []
    for blocks in answers:
        blocks = [block if searching else _without_citations(block) for block in blocks if is_wanted(block)]
        while blocks and blocks[-1]["type"] in THINKING:
            blocks.pop()
        kept.append(blocks)
    return kept


def _blocks_of(step: Step) -> list[dict]:
    """What the model gave, exactly. Of an answer from another model only the text and the calls are known."""
    if step.replay is not None:
        return json.loads(step.replay["content"])
    calls = [{"type": "tool_use", "id": call.id, "name": call.name, "input": call.input} for call in step.calls]
    return [{"type": "text", "text": step.text}, *calls]


def _without_citations(block: dict) -> dict:
    """They point into search results, which are not sent."""
    return {name: value for name, value in block.items() if name != "citations"}


def _result(outcome: ToolOutcome, sees: bool, reads_pdfs: bool) -> dict:
    content = _content(outcome.blocks, sees, reads_pdfs) or [{"type": "text", "text": "The tool gave no output."}]
    result = {"type": "tool_result", "tool_use_id": outcome.call_id, "content": content}
    return result | ({"is_error": True} if outcome.failed else {})


def _content(blocks: list[Block], sees: bool, reads_pdfs: bool) -> list[dict]:
    content = []
    for block in blocks:
        match block:
            case Text(text):
                content += [{"type": "text", "text": text}] if text.strip() else []
            case Image(data, mime) if sees and len(data) <= PICTURE_BYTES:
                content.append({"type": "image", "source": _base64(data, mime)})
            case Image():
                why = "is too large for this model. A smaller copy would work" if sees else "this model cannot see"
                content.append({"type": "text", "text": f"[a picture, which {why}]"})
            case Pdf(data, name) if reads_pdfs:
                content.append({"type": "document", "title": name, "source": _base64(data, "application/pdf")})
            case Pdf(_, name, text):
                content.append({"type": "text", "text": framed(name, text)})
    return content


def _base64(data: bytes, mime: str) -> dict:
    return {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}


# ---- what comes back ----


async def _frames(response: httpx2.Response) -> AsyncGenerator[dict]:
    """The events of a stream up to its end. An answer in one piece is given out the same way."""
    if message := whole_answer(response):
        for frame in _as_frames(message):
            yield frame
        return
    async with aclosing(read_events(response)) as events:
        async for event in events:
            if frame := json_object(event.data):
                yield frame
                if frame.get("type") == "message_stop":
                    break
        await drain(events)


def _as_frames(message: dict) -> Iterator[dict]:
    for index, block in enumerate(message.get("content") or []):
        yield {"type": "content_block_start", "index": index, "content_block": block}
        yield {"type": "content_block_stop", "index": index}
    yield {"type": "message_delta", "delta": message, "usage": message.get("usage")}


class _Answer:
    """One answer, put together from the events of its stream."""

    def __init__(self, target: Target):
        self.target = target
        self.began = False
        self.stop_reason: str | None = None
        self.usage: dict = {}
        self.blocks: dict[int, dict] = {}  # by index, the way they go back
        self.complete: set[int] = set()
        self.written: dict[int, str] = {}  # the arguments of calls, while they are being written
        self.calls: list[ToolCallReady] = []
        self.queries: dict[str, str] = {}
        self.cited: set[str] = set()

    def read(self, frame: dict) -> Iterator[Event]:
        """What one event of the stream adds. Unknown ones and pieces of unknown blocks add nothing."""
        self.began = True
        match frame:
            case {"type": "message_start", "message": {"usage": usage}}:
                self._count(usage)
                # The question is paid for also when the answer is stopped. How long that got is only told at the end.
                yield replace(self._total(), output=0)
            case {"type": "content_block_start", "index": index, "content_block": block}:
                self.blocks[index] = block
                yield from self._begin(index, block)
            case {"type": "content_block_delta", "index": index, "delta": delta} if index in self.blocks:
                yield from self._grow(index, self.blocks[index], delta)
            case {"type": "content_block_stop", "index": index} if index in self.blocks:
                self.complete.add(index)
                yield from self._complete(index, self.blocks[index])
            case {"type": "message_delta", "delta": delta}:
                self.stop_reason = delta.get("stop_reason") or self.stop_reason
                self._count(frame.get("usage"))
            case {"type": "message_stop"}:
                self.stop_reason = self.stop_reason or "end_turn"
            case {"type": "error"}:
                raise refusal_in_stream(self.target, frame)

    def finish(self, prefix: str, alone: bool) -> Iterator[Event]:
        """The end of the answer. Calls wait until here, because one from a cut-off answer must not run.

        `alone` says that the answer was made without the thinking before it.
        """
        if self.stop_reason is None:
            raise interrupted(self.target, self.began)
        if self.stop_reason in SPOILED:
            yield self._total()
            raise ProviderError(*SPOILED[self.stop_reason])
        reason = REASONS.get(self.stop_reason, "stop")
        if reason == "tools":
            yield from self.calls
        yield self._total()
        replay = {"content": self._content(), "prefix": prefix, "alone": alone}
        yield Done(reason, None if reason == "refusal" else replay)

    def _begin(self, index: int, block: dict) -> Iterator[Event]:
        match block:
            case {"type": "text", "text": text} if text:  # only when the answer came in one piece
                yield TextDelta(text)
            case {"type": "thinking", "thinking": text} if text:
                yield ReasoningDelta(text, index)
            case {"type": "tool_use", "id": call_id, "name": name}:
                yield ToolCallStarted(call_id, name)
            case {"type": "web_search_tool_result", "tool_use_id": search_id}:
                yield ProviderSearch(search_id, self.queries.get(search_id, ""), done=True)

    def _grow(self, index: int, block: dict, delta: dict) -> Iterator[Event]:
        match delta:
            case {"type": "text_delta", "text": text} if text:
                block["text"] = block.get("text", "") + text
                yield TextDelta(text)
            case {"type": "thinking_delta", "thinking": text} if text:
                block["thinking"] = block.get("thinking", "") + text
                yield ReasoningDelta(text, index)
            case {"type": "signature_delta", "signature": signature}:
                block["signature"] = signature
            case {"type": "input_json_delta", "partial_json": piece}:
                self.written[index] = self.written.get(index, "") + piece
            case {"type": "citations_delta", "citation": citation}:
                block["citations"] = [*(block.get("citations") or []), citation]
                yield from self._cite(citation)

    def _complete(self, index: int, block: dict) -> Iterator[Event]:
        if block["type"] not in ("tool_use", "server_tool_use"):
            return
        written = self.written.get(index)
        arguments = json_object(written) if written else block.get("input") or {}
        block["input"] = arguments or {}
        if block["type"] == "tool_use":
            broken = written if arguments is None else None
            self.calls.append(ToolCallReady(block["id"], block["name"], block["input"], broken))
        elif query := block["input"].get("query"):
            self.queries[block["id"]] = query
            yield ProviderSearch(block["id"], query)

    def _cite(self, citation: dict) -> Iterator[Event]:
        url = citation.get("url")
        if url and url not in self.cited:
            self.cited.add(url)
            yield Sources([Source(url, citation.get("title") or "")])

    def _count(self, usage: dict | None) -> None:
        """Later numbers are totals, and leave out what has not changed."""
        self.usage |= {name: value for name, value in (usage or {}).items() if value is not None}

    def _total(self) -> Usage:
        fresh, cached, written = (
            self.usage.get(name, 0)
            for name in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        )
        details = self.usage.get("output_tokens_details", {})
        return Usage(
            input=fresh + cached + written,
            output=self.usage.get("output_tokens", 0),
            cached=cached,
            cache_write=written,
            reasoning=details.get("thinking_tokens", 0),
        )

    def _content(self) -> str:
        """As text, because Postgres sorts the keys of what it stores, and in another order it is new to the cache."""
        blocks = [
            block for index, block in sorted(self.blocks.items()) if index in self.complete or block["type"] == "text"
        ]
        return json.dumps(blocks)


# ---- the list of models ----


def _can_be_used(entry: Any) -> bool:
    """The list also remembers models that are gone."""
    return isinstance(entry, dict) and bool(entry.get("id")) and entry.get("lifecycle") != "retired"


def _described(entry: dict) -> ModelInfo:
    """What the list leaves open stays unset, so that the catalog can fill it in."""
    can = entry.get("capabilities")
    facts = {
        "name": entry.get("display_name"),
        "context": entry.get("max_input_tokens"),
        "max_output": entry.get("max_tokens"),
        "images": _says(can, "image_input"),
        "pdfs": _says(can, "pdf_input"),
        "web_search": _says(can, "server_tools", "web_search"),
        "reasoning": _reasoning(can),
        "released": _day(entry.get("created_at")),
        "ends": _day(entry.get("retires_at")),
    }
    return ModelInfo(id=entry["id"], **{name: fact for name, fact in facts.items() if fact is not None})


def _says(can: Any, *path: str) -> bool | None:
    """Whether a capability is supported. None when the list has nothing about it."""
    for name in (*path, "supported"):
        can = can.get(name) if isinstance(can, dict) else None
    return can


def _reasoning(can: Any) -> Reasoning | None:
    levels = [level for level in LEVELS if _says(can, "effort", level)]
    adaptive, budget, disabled, between_tools = (
        _says(can, "thinking", "types", name) for name in ("adaptive", "enabled", "disabled", "between_tools")
    )
    if adaptive and levels:
        return Reasoning(efforts=levels, can_turn_off=bool(disabled or between_tools))
    return Reasoning(default="none", can_turn_off=True) if budget else None


def _day(moment: str | None) -> str | None:
    """1970 stands for a day nobody knows."""
    return moment[:10] if moment and not moment.startswith("1970") else None
