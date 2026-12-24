"""Chat Completions, the protocol that most providers and local servers have in common.

They agree on the outline and differ in the details. What a provider wants differently is in profiles.py. What
comes back is read tolerantly instead, because the same server can change its form with the model or the version.
"""

import asyncio
import base64
import hashlib
import json
import re
from collections.abc import AsyncGenerator, Iterator
from contextlib import AsyncExitStack, aclosing, suppress
from dataclasses import dataclass, field
from itertools import batched
from typing import Any
from uuid import uuid4

import httpx2

from app.providers.base import (
    Block,
    Done,
    Event,
    Image,
    ImageMade,
    Learned,
    ModelInfo,
    Pdf,
    ProviderError,
    ReasoningDelta,
    ReplyTurn,
    Request,
    Step,
    Target,
    Text,
    TextDelta,
    ToolCallReady,
    ToolCallStarted,
    ToolOutcome,
    ToolSpec,
    Usage,
    UserTurn,
)
from app.providers.http import (
    bearer,
    drain,
    interrupted,
    json_object,
    open_stream,
    post_json,
    read_events,
    refusal,
    refusal_in_stream,
    whole_answer,
    without_refused,
)
from app.providers.model_lists import list_models
from app.providers.profiles import ChatProfile, chat_profile

LAST_WORDS_SECONDS = 2.0  # for the count of tokens, which comes after the reason to stop
EMBEDDINGS_AT_ONCE = 96  # the smallest limit among the providers
EMBEDDING_SECONDS = 120.0  # a local runtime may have to load the model first

THOUGHTS = ("reasoning_content", "reasoning")  # some send both with the same text, so the first one counts
THINKING_FIELDS = {*THOUGHTS, "reasoning_details"}
CLAUDE_FORMAT = "anthropic-claude-v1"
SIGNED_FORMATS = {CLAUDE_FORMAT, "google-gemini-v1"}  # thinking without a signature is refused there
CACHE = {"cache_control": {"type": "ephemeral"}}
STARTS_THINKING = "starts_thinking"  # a quirk: the answer begins in the middle of the thinking
TOOLS_OR_THINKING = "tools_or_thinking"  # a quirk: from GPT-5.4 on OpenAI takes tools here only without thinking

OURS = {"model", "stream", "messages", "tools"}  # never taken from the settings a person made by hand
# What a request calls a field, and what Podium calls it.
QUIRKS = {
    **dict.fromkeys(("reasoning_effort", "thinking", *THINKING_FIELDS), "reasoning"),
    **dict.fromkeys(("max_tokens", "max_completion_tokens"), "max_output"),
    **dict.fromkeys(("tool", "tool_choice"), "tools"),
    **dict.fromkeys(("image", "image_url"), "images"),
}

REASONS = {
    **dict.fromkeys(("length", "max_tokens", "model_length", "model_context_window_exceeded"), "length"),
    **dict.fromkeys(("content_filter", "sensitive"), "filtered"),
}  # everything else means that the model was done
BROKEN = {"error", "insufficient_system_resource"}


class Adapter:
    def stream(self, http: httpx2.AsyncClient, target: Target, request: Request) -> AsyncGenerator[Event]:
        question = _Question(http, target, request)
        return without_refused(target.quirks.get(request.model.id, ()), question.ask, question.quirk_of)

    async def models(self, http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
        return await list_models(http, target)

    async def embed(self, http: httpx2.AsyncClient, target: Target, model: str, texts: list[str]) -> list[list[float]]:
        return await embed(http, target, {"model": model}, texts)


async def embed(http: httpx2.AsyncClient, target: Target, body: dict, texts: list[str]) -> list[list[Any]]:
    """One entry per text, in the same order. Both protocols of OpenAI share this address."""
    url, found = f"{target.base_url}/embeddings", []
    for group in batched(texts, EMBEDDINGS_AT_ONCE, strict=False):
        question = body | {"input": list(group)}
        answer = await post_json(http, target, url, question, headers=bearer(target), seconds=EMBEDDING_SECONDS)
        rows = answer.get("data") if isinstance(answer, dict) else None
        rows = sorted(rows or [], key=lambda row: row.get("index") or 0)
        vectors = [row["embedding"] for row in rows if row.get("embedding")]
        if len(vectors) != len(group):  # every text after the missing one would get the vector of another
            text = f"{target.name} did not give a vector for every text. Pick another model for this."
            raise ProviderError("bad_response", text)
        found += vectors
    return found


# ---- one request ----


class _Question:
    """A request to one provider, which can be asked again without the fields it refused."""

    def __init__(self, http: httpx2.AsyncClient, target: Target, request: Request):
        self.http, self.target, self.request = http, target, request
        self.profile = chat_profile(target.preset)
        self.body: dict = {}  # as it was sent last

    async def ask(self, left_out: frozenset[str]) -> AsyncGenerator[Event]:
        async with AsyncExitStack() as stack:
            conversation = self._prepare(left_out)
            try:
                response = await stack.enter_async_context(self._send())
            except ProviderError as error:
                if not self._refuses_signature(error):
                    raise
                conversation = self._prepare(left_out, signed=False)
                response = await stack.enter_async_context(self._send())
            inside = STARTS_THINKING in left_out and self.request.effort != "none"
            answer = _Answer(self.target, self.request.tools, inside)
            async with aclosing(_frames(self.target, response)) as frames:
                async for frame in frames:
                    for event in answer.read(frame):
                        yield event
                    if answer.stopped:
                        for event in await _last_words(frames, answer):
                            yield event
                        break
        for event in answer.finish(conversation.prefix() if conversation.is_claude else None):
            yield event

    def quirk_of(self, error: ProviderError) -> str | None:
        """Which of our fields was refused. None when we did not send it, or when leaving it out would not help."""
        said = error.detail.lower()
        if "tools with reasoning_effort" in said and "tools" in self.body:
            return TOOLS_OR_THINKING
        if not error.param:
            return "provider" if "no endpoints found that" in said and "provider" in self.body else None
        first, *inner = filter(None, re.split(r"\W+", error.param.lower()))
        if first == "messages":
            quirk = next((QUIRKS[word] for word in inner if word in QUIRKS), None)
            if "cache_control" in inner:
                quirk = "cache_control"
            elif "role" in inner and "system" in said:
                quirk = "system"
        elif first == "tools" and inner:
            return None  # one odd tool must not cost the others
        else:
            quirk = self._ours(first)
        return quirk if quirk in self._sent() else None

    def _send(self):
        url = f"{self.target.base_url}/chat/completions"
        return open_stream(self.http, self.target, url, self.body, headers=bearer(self.target))

    def _refuses_signature(self, error: ProviderError) -> bool:
        signed = any("reasoning_details" in message for message in self.body["messages"])
        return signed and error.status == 400 and "signature" in error.detail.lower()

    def _ours(self, name: str) -> str:
        theirs = {other: ours for ours, other in self.profile.names.items()}
        return QUIRKS.get(name) or theirs.get(name, name)

    def _sent(self) -> set[str]:
        """The names of everything in the last request that can be left out."""
        sent = {self._ours(name) for name in self.body.keys() - {"model", "stream", "messages"}}
        if self.request.system:
            sent.add("system")
        for message in self.body["messages"]:
            sent |= {"reasoning"} if message.keys() & THINKING_FIELDS else set()
            for part in message["content"] if isinstance(message["content"], list) else []:
                sent |= {QUIRKS.get(name, name) for name in part.keys() & {"image_url", "cache_control"}}
        return sent

    def _prepare(self, left_out: frozenset[str], signed: bool = True) -> "_Conversation":
        request, profile = self.request, self.profile
        tools = [] if "tools" in left_out or request.model.tools is False else _tools(request.tools)
        conversation = _Conversation(request, profile, tools, left_out, signed)
        fields = self._fields(tools)
        fields |= profile.off if tools and TOOLS_OR_THINKING in left_out else {}  # saying nothing is not enough
        fields = {name: value for name, value in fields.items() if self._ours(name) not in left_out}
        # The messages come last, so that everything before them is the same text every time.
        self.body = {"model": request.model.id, "stream": True, **fields}
        self.body |= ({"tools": tools} if tools else {}) | {"messages": conversation.messages()}
        return conversation

    def _fields(self, tools: list[dict]) -> dict:
        request, profile = self.request, self.profile
        fields = {"stream_options": {"include_usage": True}} if profile.asks_for_usage else {}
        fields |= profile.always
        fields |= profile.with_tools if tools else {}
        fields |= profile.with_thinking if request.model.reasoning is not None else {}
        if profile.chat_id and request.cache_key:
            fields[profile.chat_id] = request.cache_key
        if request.max_output:
            fields[profile.longest] = request.max_output
        return fields | self._thinking() | self._by_hand()

    def _thinking(self) -> dict:
        effort = self.request.effort
        if effort is None or not knows_effort(self.request.model, effort):
            return {}
        if effort == "none":
            return self.profile.off
        value: Any = effort
        for name in reversed(self.profile.level):
            value = {name: value}
        return value

    def _by_hand(self) -> dict:
        """What the person set for this model, under the names this provider has for it."""
        params = {name: value for name, value in self.request.params.items() if value is not None and name not in OURS}
        longest = dict.fromkeys(("max_tokens", "max_completion_tokens"), self.profile.longest)
        return {(longest | self.profile.names).get(name, name): value for name, value in params.items()}


def knows_effort(model: ModelInfo, effort: str) -> bool:
    """A level the model does not have would be refused. Of many models nobody says which ones they have."""
    known = model.reasoning
    if known is None or not known.efforts:
        return True
    return known.can_turn_off if effort == "none" else effort in known.efforts


# ---- tools ----

_LOOKAROUND = re.compile(r"\(\?<?[=!]")
_NAMED = {"properties", "patternProperties", "$defs", "definitions"}  # their keys are names, not words of the schema
_LITERAL = {"enum", "const", "default", "example", "examples", "required"}


def _tools(tools: list[ToolSpec]) -> list[dict]:
    """Sorted, so that the same tools are the same text to the cache."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool_schema(tool.schema),
            },
        }
        for tool in sorted(tools, key=lambda tool: tool.name)
    ]


def tool_schema(schema: dict) -> dict:
    """The schema of a tool without what some providers refuse. MCP servers may send any JSON Schema.

    The outermost level has to be an object with properties. Of several forms it could take, only the first
    list of required names is kept: a tool checks its arguments itself.
    """
    root = _behind_reference(schema, schema)
    forms = [form for name in ("oneOf", "anyOf", "allOf") for form in root.pop(name, None) or []]
    properties: dict = {}
    for form in [root, *(_behind_reference(form, schema) for form in forms)]:
        properties = (form.get("properties") or {}) | properties
    return _cleaned({**root, "type": "object", "properties": properties})


def _behind_reference(schema: Any, root: dict) -> dict:
    """A copy, in which a reference is replaced by what it points to."""
    schema = dict(schema) if isinstance(schema, dict) else {}
    place = schema.pop("$ref", None)
    if not isinstance(place, str):
        return schema
    found: Any = root
    for name in place.removeprefix("#").strip("/").split("/"):
        found = found.get(name) if isinstance(found, dict) else None
    return (found if isinstance(found, dict) else {}) | schema


def _cleaned(schema: Any) -> Any:
    if isinstance(schema, list):
        return [_cleaned(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    cleaned = {}
    for name, value in schema.items():
        if _is_refused(name, value):
            continue
        if name in _NAMED and isinstance(value, dict):
            value = {key: _cleaned(item) for key, item in value.items()}
        elif name not in _LITERAL:
            value = _cleaned(value)
        cleaned[name] = value
    match cleaned.get("allOf"):
        case [{"$ref": _} as only]:
            del cleaned["allOf"]
            return only | cleaned
    return cleaned


def _is_refused(name: str, value: Any) -> bool:
    if name == "pattern":
        return isinstance(value, str) and bool(_LOOKAROUND.search(value))
    return name in ("$schema", "$id", "propertyNames") or (name == "additionalProperties" and value is False)


# ---- the chat, as messages ----


class _Conversation:
    """Puts the messages of a request together, turn by turn."""

    def __init__(
        self, request: Request, profile: ChatProfile, tools: list[dict], left_out: frozenset[str], signed: bool
    ):
        self.request, self.profile, self.tools, self.left_out = request, profile, tools, left_out
        self.signed = signed  # whether signed thinking may go back at all
        self.is_claude = profile.marks_cache and request.model.id.startswith("anthropic/")
        self.sees = request.model.images is not False and "images" not in left_out
        self._messages: list[dict] = []
        self._hash = hashlib.sha256(json.dumps(tools, sort_keys=True).encode())
        self._hashed = 0
        self._begin()
        for turn in request.turns:
            if isinstance(turn, UserTurn):
                self._add_user(self._parts(turn.blocks))
            else:
                self._add_reply(turn)

    def prefix(self) -> str:
        """A hash of everything so far. Claude's thinking is signed together with all that stood before it."""
        for message in self._messages[self._hashed :]:
            self._hash.update(json.dumps(message, sort_keys=True).encode())
        self._hashed = len(self._messages)
        return self._hash.hexdigest()

    def messages(self) -> list[dict]:
        messages = [message | {"content": _joined(message["content"])} for message in self._messages]
        if self.is_claude and self.request.cache_key and "cache_control" not in self.left_out:
            _mark_for_cache(messages)
        return messages

    def _begin(self) -> None:
        """A model that knows no system message reads the same words at the beginning of the first question."""
        system = self.request.system
        if system and "system" in self.left_out:
            self._add_user([_text(system)])
        elif system:
            self._messages.append({"role": "system", "content": system})

    def _add_user(self, parts: list[dict]) -> None:
        """Two messages of the person in a row become one, because some models only know the two taking turns."""
        if not parts:
            return
        last = self._messages[-1]["role"] if self._messages else None
        if last == "tool" and self.profile.answer_after_tools:
            self._messages.append({"role": "assistant", "content": "[This reply was stopped here.]"})
        if last == "user":
            self._messages[-1]["content"] += parts
        else:
            self._messages.append({"role": "user", "content": parts})

    def _add_reply(self, turn: ReplyTurn) -> None:
        for step in turn.steps:
            if step.calls and not self.tools:
                self._tell(step)
                continue
            message = self._own(step.replay) if step.replay else self._plain(step)
            self._keep_finished(message, step)
            if message["content"] or message.get("tool_calls") or message.get("images"):
                self._messages.append(self._filled(message))
                self._add_results(step, message)

    def _own(self, replay: dict) -> dict:
        """An answer of this model as it gave it. Thinking stays away where it would be refused."""
        message = dict(replay["message"])
        if "reasoning" in self.left_out:
            message = {name: value for name, value in message.items() if name not in THINKING_FIELDS}
            if isinstance(message["content"], list):
                message["content"] = "".join(part.get("text", "") for part in message["content"])
        details = message.pop("reasoning_details", None) or []
        if self.is_claude and details and replay.get("prefix") != self.prefix():
            details = [detail for detail in details if detail.get("format") != CLAUDE_FORMAT]
        return message | ({"reasoning_details": details} if details and self.signed else {})

    def _plain(self, step: Step) -> dict:
        message: dict = {"role": "assistant", "content": step.text if step.text.strip() else None}
        calls = [_call(call.id, call.name, json.dumps(call.input, ensure_ascii=False)) for call in step.calls]
        return message | ({"tool_calls": calls} if calls else {})

    def _keep_finished(self, message: dict, step: Step) -> None:
        """A call without a result would be refused, and so would every later message of this chat."""
        finished = {outcome.call_id for outcome in step.outcomes}
        calls = [call for call in message.pop("tool_calls", None) or [] if call["id"] in finished]
        if calls:
            message["tool_calls"] = [call | {"id": self._id(call["id"])} for call in calls]

    def _filled(self, message: dict) -> dict:
        """One space stands for the thinking of another model, where a message without any would be refused."""
        wanted = {"answers": True, "calls": "tool_calls" in message, "": False}[self.profile.filler]
        missing = wanted and not message.get("reasoning_content")
        return message | ({"reasoning_content": " "} if missing else {})

    def _add_results(self, step: Step, message: dict) -> None:
        """Where the result of a tool can only be text, its pictures follow in a message of their own."""
        sent, pictures = {call["id"] for call in message.get("tool_calls", [])}, []
        for outcome in step.outcomes:
            if self._id(outcome.call_id) not in sent:
                continue
            text, others = self._result(outcome)
            if others and self.profile.pictures_in_results:
                content = [_text(text), *others] if text else others
            elif others:
                content = "\n\n".join(filter(None, [text, "[Its pictures are in the next message.]"]))
                pictures += [_text(f"[Pictures from the tool {outcome.name}]"), *others]
            else:
                content = text or "The tool gave no output."
            self._messages.append({"role": "tool", "tool_call_id": self._id(outcome.call_id), "content": content})
        self._add_user(pictures)

    def _tell(self, step: Step) -> None:
        """Calls as text, for a model that gets no tools. A server may refuse a chat with calls in it then."""
        used = [f"[Used the tool {call.name} with {json.dumps(call.input, ensure_ascii=False)}]" for call in step.calls]
        text = "\n\n".join(filter(None, [step.text.strip(), *used]))
        self._messages.append(self._filled({"role": "assistant", "content": text}))
        for outcome in step.outcomes:
            result, others = self._result(outcome)
            about = f"[The tool {outcome.name} {'failed' if outcome.failed else 'answered'}]"
            self._add_user([_text(f"{about}\n{result or 'The tool gave no output.'}"), *others])

    def _result(self, outcome: ToolOutcome) -> tuple[str, list[dict]]:
        parts = self._parts(outcome.blocks)
        texts = [part["text"] for part in parts if part["type"] == "text"]
        return "\n\n".join(texts), [part for part in parts if part["type"] != "text"]

    def _id(self, call_id: str) -> str:
        if not self.profile.short_ids or re.fullmatch(r"[a-zA-Z0-9]{9}", call_id):
            return call_id
        return hashlib.sha256(call_id.encode()).hexdigest()[:9]

    def _parts(self, blocks: list[Block]) -> list[dict]:
        parts = []
        for block in blocks:
            match block:
                case Text(text):
                    parts += [_text(text)] if text.strip() else []
                case Image(data, mime) if self.sees:
                    parts.append({"type": "image_url", "image_url": {"url": data_url(data, mime)}})
                case Image():
                    parts.append(_text("[a picture, which this model cannot see]"))
                case Pdf() if self.request.model.pdfs and self.profile.pdf:
                    parts.append(self._pdf(block))
                case Pdf(_, name, text):
                    parts.append(_text(f'<file name="{name}">\n{text}\n</file>'))
        return parts

    def _pdf(self, pdf: Pdf) -> dict:
        url = data_url(pdf.data, "application/pdf")
        value = {"filename": pdf.name, "file_data": url} if self.profile.pdf == "file" else url
        return {"type": self.profile.pdf, self.profile.pdf: value}


def data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _call(call_id: str, name: str, arguments: str) -> dict:
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


def _joined(content: Any) -> Any:
    """Parts that are all text become one text. Smaller servers know nothing else."""
    if isinstance(content, list) and all(part["type"] == "text" for part in content):
        return "\n\n".join(part["text"] for part in content)
    return content


def _mark_for_cache(messages: list[dict]) -> None:
    """Behind the system message for the next chat, and behind the newest words for the next message of this one."""
    system = [message for message in messages[:1] if message["role"] == "system"]
    for message in [*system, *messages[-1:]]:
        content = message["content"]
        parts = [_text(content)] if isinstance(content, str) else list(content or [])
        last = max((place for place, part in enumerate(parts) if part["type"] == "text"), default=None)
        if last is not None:
            parts[last] = parts[last] | CACHE
            message["content"] = parts


# ---- what comes back ----


async def _frames(target: Target, response: httpx2.Response) -> AsyncGenerator[dict]:
    """The events of a stream up to its end. An answer in one piece is given out the same way."""
    if answer := whole_answer(response):
        yield answer
        return
    async with aclosing(read_events(response)) as events:
        async for event in events:
            if event.data.strip() == "[DONE]":
                break
            frame = json_object(event.data)
            if event.name == "error" or (frame and frame.get("error")):
                raise refusal_in_stream(target, frame or event.data)
            if frame:
                yield frame
        await drain(events)


async def _last_words(frames: AsyncGenerator[dict], answer: "_Answer") -> list[Event]:
    """What follows the reason to stop. The answer is complete, so a connection that breaks now does no harm."""
    late: list[Event] = []
    with suppress(TimeoutError, httpx2.RequestError):
        async with asyncio.timeout(LAST_WORDS_SECONDS):
            async for frame in frames:
                late += answer.read(frame)
    return late


@dataclass(slots=True)
class _Call:
    """A call while it is being written."""

    theirs: str  # its id from the server, which may be missing or used twice
    id: str = ""
    name: str = ""
    arguments: str = ""
    more: dict = field(default_factory=dict)


class _Answer:
    """One answer, put together from the pieces of its stream."""

    def __init__(self, target: Target, tools: list[ToolSpec], inside: bool):
        self.target, self.tools = target, tools
        self.began = False
        self.stopped = ""  # the server's own word for why
        self.refused = False
        self.usage: dict | None = None
        self.text = ""
        self.tags = _Tags(inside)
        self.thoughts, self.thoughts_field = "", ""
        self.details: list[dict] = []
        self.images: list[dict] = []
        self.calls: list[_Call] = []
        self.by_index: dict[int | None, _Call] = {}

    def read(self, frame: dict) -> Iterator[Event]:
        """What one event of the stream adds. Any key can be missing or null."""
        self.began = True
        usage = frame.get("usage") or (frame.get("x_groq") or {}).get("usage")
        self.usage = usage or self.usage
        choices = frame.get("choices")
        if not choices:
            return
        delta = choices[0].get("delta") or choices[0].get("message") or {}
        yield from self._think(delta)
        yield from self._say(delta.get("content"))
        if refusing := delta.get("refusal"):
            self.refused = True
            yield TextDelta(refusing)
        yield from self._draw(delta.get("images") or [])
        for piece in delta.get("tool_calls") or []:
            yield from self._write_call(piece)
        self.stopped = choices[0].get("finish_reason") or self.stopped
        if self.stopped in BROKEN:
            raise refusal(self.target, 500, {}, b"")

    def finish(self, prefix: str | None) -> Iterator[Event]:
        """The end of the answer. Calls wait until here, because one from a cut-off answer must not run."""
        if not self.stopped:
            raise interrupted(self.target, self.began)
        reason = "refusal" if self.refused else REASONS.get(self.stopped, "stop")
        calls = [call for call in self.calls if call.name] if reason == "stop" else []
        yield from self._show(self.tags.close(answered=reason == "stop" and not calls))
        yield from map(_ready, calls)
        if self.usage:
            yield _usage(self.usage)
        yield Done("tools" if calls else reason, None if self.refused else self._replay(calls, prefix))

    # ---- thinking and text ----

    def _think(self, delta: dict) -> Iterator[Event]:
        """The same thinking can come in several fields at once. Only one of them is read."""
        if details := delta.get("reasoning_details"):
            for detail in details:
                place = self._join(detail)
                if text := detail.get("text") or detail.get("summary"):
                    self.tags.expect_none()
                    yield ReasoningDelta(text, place)
            return
        name = next((name for name in THOUGHTS if delta.get(name) and isinstance(delta[name], str)), None)
        if name:
            yield self._thought(name, delta[name])

    def _thought(self, name: str, text: str) -> ReasoningDelta:
        self.thoughts_field = self.thoughts_field or name
        self.thoughts += text
        self.tags.expect_none()
        return ReasoningDelta(text)

    def _join(self, detail: dict) -> int:
        """Pieces of one thought become one again. Encrypted ones are never joined."""
        last = self.details[-1] if self.details else {}
        kind = detail.get("type")
        written = {"reasoning.text": "text", "reasoning.summary": "summary"}.get(kind)
        same = last.get("type") == kind and last.get("index") == detail.get("index")
        if written and same:
            text = (last.get(written) or "") + (detail.get(written) or "")
            known = {name: value for name, value in last.items() if value is not None}
            self.details[-1] = detail | known | {written: text}
        else:
            self.details.append(detail)
        return len(self.details) - 1

    def _say(self, content: Any) -> Iterator[Event]:
        """Mistral sends a text, or a list of parts when the model thinks."""
        if isinstance(content, str):
            yield from self._show(self.tags.feed(content))
            return
        for part in content or []:
            match part:
                case {"type": "text", "text": str(text)}:
                    yield from self._show(self.tags.feed(text))
                case {"type": "thinking", "thinking": thinking}:
                    pieces = thinking if isinstance(thinking, list) else [{"text": thinking}]
                    if text := "".join(piece.get("text") or "" for piece in pieces):
                        yield self._thought("content", text)

    def _show(self, pieces: Iterator[tuple[str, str]]) -> Iterator[Event]:
        """What stood in tags is not kept for the next request. The model's template throws it away as well."""
        for kind, text in pieces:
            if kind == "closed":
                self.text = ""  # all of it was thinking, which nobody could know before
                yield Learned(STARTS_THINKING)
            elif text and kind == "thinking":
                yield ReasoningDelta(text)
            elif text:
                self.text += text
                yield TextDelta(text)

    def _draw(self, images: list[dict]) -> Iterator[Event]:
        for image in images:
            url = (image.get("image_url") or {}).get("url") or ""
            if found := re.match(r"data:([\w/+.-]+);base64,", url):
                self.images.append(image)
                yield ImageMade(base64.b64decode(url[found.end() :]), found[1])

    # ---- calls ----

    def _write_call(self, piece: dict) -> Iterator[Event]:
        function = piece.get("function") or {}
        written = function.get("arguments") or ""
        written = written if isinstance(written, str) else json.dumps(written, ensure_ascii=False)
        call = self._call_of(piece, function.get("name"))
        name = _as_spelled_here(function["name"], self.tools) if function.get("name") else ""
        if name and (written.strip() or name != call.name) and _is_whole(call.arguments):  # another, marked the same
            if (name, written) == (call.name, call.arguments):
                return  # or the same one, said twice. It must not run twice.
            call = self._new_call(call.theirs)
            self.by_index[piece.get("index")] = call
        if name and not call.name:
            call.name = name
            taken = {other.id for other in self.calls}
            call.id = call.theirs if call.theirs and call.theirs not in taken else f"call_{uuid4().hex}"
            yield ToolCallStarted(call.id, call.name)
        call.arguments += written
        if piece.get("extra_content"):  # Gemini signs its calls there
            call.more["extra_content"] = piece["extra_content"]

    def _call_of(self, piece: dict, name: str | None) -> _Call:
        """The call a piece belongs to. Servers mark it by number, by id, or only by the order."""
        theirs, index = piece.get("id") or "", piece.get("index")
        if index is not None:
            call = self.by_index.get(index)
            is_another = call and name and theirs and call.theirs and theirs != call.theirs
            if call is None or is_another:
                call = self.by_index[index] = self._new_call(theirs)
            return call
        known = next((call for call in reversed(self.calls) if theirs and call.theirs == theirs), None)
        if known or (self.calls and not name):
            return known or self.calls[-1]
        return self._new_call(theirs)

    def _new_call(self, theirs: str) -> _Call:
        self.calls.append(_Call(theirs))
        return self.calls[-1]

    # ---- the next request ----

    def _replay(self, calls: list[_Call], prefix: str | None) -> dict | None:
        """This answer as the provider wants to see it again: the thinking stands where it came."""
        text = self.text if self.text.strip() else ""
        if not (text or calls or self.images):
            return None
        message: dict = {"role": "assistant", "content": text or (None if calls else "")}
        if self.thoughts_field == "content":
            thinking = {"type": "thinking", "thinking": [_text(self.thoughts)]}
            message["content"] = [thinking, *([_text(text)] if text else [])]
        elif self.thoughts_field:
            message[self.thoughts_field] = self.thoughts
        if details := [detail for detail in self.details if not _lacks_signature(detail)]:
            message["reasoning_details"] = details
        if self.images:
            message["images"] = self.images
        if calls:
            message["tool_calls"] = [
                _call(call.id, call.name, call.arguments if arguments_in(call.arguments) else "{}") | call.more
                for call in calls
            ]
        return {"message": message} | ({"prefix": prefix} if prefix else {})


def _is_whole(arguments: str) -> bool:
    """Whether nothing can follow any more. The last sign is looked at first, because this is asked for every piece."""
    return arguments.rstrip().endswith("}") and arguments_in(arguments) is not None


def _lacks_signature(detail: dict) -> bool:
    is_signed_kind = detail.get("type") == "reasoning.text" and detail.get("format") in SIGNED_FORMATS
    return is_signed_kind and not detail.get("signature")


def _as_spelled_here(name: str, tools: list[ToolSpec]) -> str:
    """LM Studio shows a model all names in snake_case, and nobody says whether they come back changed."""
    if any(tool.name == name for tool in tools):
        return name

    def letters(text: str) -> str:
        return re.sub(r"[\W_]", "", text).lower()

    return next((tool.name for tool in tools if letters(tool.name) == letters(name)), name)


def arguments_in(text: str) -> dict | None:
    """The arguments of a call. None when they are not a JSON object. A tool without any may get no text at all."""

    def refuse(constant: str) -> None:
        raise ValueError(f"{constant} is not JSON")

    try:
        value = json.loads(text.strip() or "{}", parse_constant=refuse)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _ready(call: _Call) -> ToolCallReady:
    arguments = arguments_in(call.arguments)
    return ToolCallReady(call.id, call.name, arguments or {}, call.arguments if arguments is None else None)


def _usage(usage: dict) -> Usage:
    asked, told = usage.get("prompt_tokens_details") or {}, usage.get("completion_tokens_details") or {}
    return Usage(
        input=usage.get("prompt_tokens") or 0,
        output=usage.get("completion_tokens") or 0,
        cached=asked.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0,
        cache_write=asked.get("cache_write_tokens") or 0,
        reasoning=told.get("reasoning_tokens") or 0,
        cost=usage.get("cost"),
    )


class _Tags:
    """Takes the thinking out of an answer that has it between <think> and </think>.

    Only a tag at the very beginning counts, because an answer may talk about the tag. Some templates put the
    opening tag into the question. Then the answer begins in the middle of the thinking, and only a closing tag
    that stands alone on a line, outside of code, gives it away.
    """

    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self, inside: bool):
        self.assumed = inside  # it began in the thinking before, so it probably does again
        self.state = "start"  # then "inside", "gap" behind the closing tag, and "text"
        self.watching = not inside  # for a closing tag that was never opened
        self.held = ""  # what could still become a tag
        self.thought = ""
        self.at_line_start = True
        self.line_begin = ""  # the first signs of the current line, for the marks around code
        self.line_end = ""  # the last letters of the current line, for an opening tag that comes in pieces
        self.in_code = False  # an answer about the tags shows them there

    def expect_none(self) -> None:
        """The thinking came in a field of its own, so tags are only text."""
        self.state, self.watching = "text", False

    def feed(self, text: str) -> Iterator[tuple[str, str]]:
        """Pairs of "text" or "thinking" and the words. "closed" says that everything so far was thinking."""
        self.held += text
        if self.state == "start":
            self._begin()
        if self.state == "inside":
            before, tag, after = self.held.partition(self.CLOSE)
            shown = before if tag else before[: len(before) - self._possible_tag(before)]
            self.held = after if tag else before[len(shown) :]
            self.thought += shown if self.assumed else ""
            yield "thinking", shown
            if tag:
                self.state, self.watching = "gap", False
        if self.state == "gap":
            self.held = self.held.lstrip("\n")
            self.state = "text" if self.held else "gap"
        if self.state == "text":
            yield from self._write()

    def close(self, answered: bool) -> Iterator[tuple[str, str]]:
        """What was held back until the end. `answered`: the model was done, so there must have been an answer."""
        if self.state == "inside":
            is_lost = self.assumed and answered  # it did not begin in its thinking this time
            yield ("text", self.thought + self.held) if is_lost else ("thinking", self.held)
        elif self.watching and self.at_line_start and not self.in_code and self.held == self.CLOSE:
            yield "closed", ""
        elif self.held.strip():
            yield "text", self.held

    def _begin(self) -> None:
        head = self.held.lstrip()
        if head.startswith(self.OPEN):
            self.state, self.held, self.assumed = "inside", head.removeprefix(self.OPEN), False
        elif not self.OPEN.startswith(head):
            self.state = "inside" if self.assumed else "text"

    def _possible_tag(self, text: str) -> int:
        lengths = range(len(self.CLOSE) - 1, 0, -1)
        return next((length for length in lengths if text.endswith(self.CLOSE[:length])), 0)

    def _write(self) -> Iterator[tuple[str, str]]:
        while self.watching and self.held:
            line, newline, rest = self.held.partition("\n")
            can_be_tag = self.at_line_start and not self.in_code
            if can_be_tag and self.CLOSE.startswith(line) and not newline:
                return
            if can_be_tag and line == self.CLOSE:
                self.state, self.watching, self.held = "gap", False, rest
                yield "closed", ""
                yield from self.feed("")
                return
            self.watching = self.OPEN not in self.line_end + line
            self.line_end = "" if newline else (self.line_end + line)[-len(self.OPEN) :]
            self.line_begin = (self.line_begin + line).lstrip()[:3]
            if newline:
                self.in_code ^= self.line_begin in ("```", "~~~")
                self.line_begin = ""
            self.at_line_start, self.held = bool(newline), rest
            yield "text", line + newline
        yield "text", self.held
        self.held = ""
