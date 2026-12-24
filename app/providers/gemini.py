"""Gemini, over Google's Interactions API.

Google wants every step of an answer back exactly as it came. The steps with its thinking are signed, and a call
that comes back without the thinking before it is refused. So an answer is kept whole. What another model did
in the same chat has no signatures, and is told as plain text.
"""

import base64
import json
import re
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import aclosing
from functools import partial
from itertools import batched
from typing import Any
from uuid import uuid4

import httpx2

from app.providers.base import (
    RATIOS,
    Block,
    Done,
    Drawing,
    Drawn,
    Event,
    Image,
    ImageMade,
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
    post_json,
    read_events,
    refusal,
    refusal_in_stream,
    whole_answer,
    without_refused,
)
from app.providers.model_lists import kind_by_name

STREAMING = {"Accept": "text/event-stream", "Api-Revision": "2026-05-20"}  # the version of steps read here
SAMPLING = {"temperature", "top_p", "top_k"}  # Gemini ignores the first two and refuses the third
WEB_SEARCH = {"type": "google_search"}
MOST_PAGES = 100  # of the list of models, against a server that always has one more
EMBEDDINGS_AT_ONCE = 100  # Google refuses more

# What a refusal calls a field, and what Podium calls it.
QUIRKS = {
    "tool": "tools",
    "tools": "tools",
    "image": "images",
    "max_output_tokens": "max_output",
}

# Inside a stream Google names the status instead of giving its number. Any other name is a problem on its side.
STATUS = {
    "invalid_argument": 400,
    "failed_precondition": 400,
    "out_of_range": 400,
    "unauthenticated": 401,
    "permission_denied": 403,
    "not_found": 404,
    "resource_exhausted": 429,
    "too_many_requests": 429,
}

FAILED = {"failed", "cancelled"}
CUT_OFF = {"incomplete", "budget_exceeded", "requires_continuation"}


class Adapter:
    def stream(self, http: httpx2.AsyncClient, target: Target, request: Request) -> AsyncGenerator[Event]:
        return without_refused(
            target.quirks.get(request.model.id, ()),
            lambda left_out: _answer(http, target, request, left_out, {}),
            lambda error: _quirk_of(error, request),
        )

    async def models(self, http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
        url = _url(target, "v1beta/models")
        found, place = [], {}
        for _ in range(MOST_PAGES):
            page = await get_json(http, target, url, headers=_headers(target), params={"pageSize": 1000} | place)
            page = page if isinstance(page, dict) else {}
            found += [_described(entry) for entry in page.get("models") or [] if _can_be_used(entry)]
            following = {"pageToken": page.get("nextPageToken")}
            if not following["pageToken"] or following == place:
                break
            place = following
        return found

    async def embed(self, http: httpx2.AsyncClient, target: Target, model: str, texts: list[str]) -> list[list[float]]:
        url = _url(target, f"v1beta/models/{model}:batchEmbedContents")
        vectors = []
        for group in batched(texts, EMBEDDINGS_AT_ONCE, strict=False):
            requests = [{"model": f"models/{model}", "content": {"parts": [{"text": text}]}} for text in group]
            answer = await post_json(http, target, url, {"requests": requests}, headers=_headers(target))
            vectors += _vectors(target, answer, len(group))
        return vectors

    async def draw(self, http: httpx2.AsyncClient, target: Target, drawing: Drawing) -> Drawn:
        request = Request(drawing.model, "", [UserTurn([*drawing.given, Text(drawing.prompt)])])
        shape = {"aspect_ratio": RATIOS[drawing.shape]} if drawing.shape else {}
        text, images, used = await _whole(http, target, request, {"response_format": {"type": "image"} | shape})
        if not images:
            problem = f"{target.name} answered without a picture. It may not allow what was asked for."
            raise ProviderError("bad_response", problem, text)
        return Drawn(images, used)

    async def transcribe(
        self, http: httpx2.AsyncClient, target: Target, model: str, recording: Recording
    ) -> WrittenDown:
        sound = {"type": "audio", "mime_type": recording.mime, "data": base64.b64encode(recording.data).decode()}
        request = Request(ModelInfo(id=model), "", [])
        text, _, used = await _whole(http, target, request, {"input": [sound], "stream": False})
        return WrittenDown(text.strip(), used)


# ---- one request ----


async def _whole(
    http: httpx2.AsyncClient, target: Target, request: Request, more: dict
) -> tuple[str, list[Image], Usage]:
    """An answer nobody watches being made: its words, its pictures and its tokens."""
    words, images, used = [], [], Usage()
    async with aclosing(_answer(http, target, request, frozenset(), more)) as events:
        async for event in events:
            match event:
                case TextDelta():
                    words.append(event.text)
                case ImageMade():
                    images.append(Image(event.data, event.mime))
                case Usage():
                    used = event
    return "".join(words), images, used


async def _answer(
    http: httpx2.AsyncClient,
    target: Target,
    request: Request,
    left_out: frozenset[str],
    more: dict,
) -> AsyncGenerator[Event]:
    """Google stops a very long answer in between and gives a token. The same request with it brings the rest.
    `more` are fields that a chat has no use for.

    When Google does not accept a signature any more, the whole chat before this answer is told as text.
    """
    url, headers = _url(target, "v1/interactions"), _headers(target, STREAMING)
    steps = [step for turn in request.turns if isinstance(turn, ReplyTurn) for step in turn.steps]
    body, alone = _body(request, left_out, _first_trusted(steps)) | more, False
    answer = _Answer(target)
    while True:
        answer.begin_part()
        try:
            async with (
                open_stream(http, target, url, body, headers=headers) as response,
                aclosing(_frames(response)) as frames,
            ):
                async for frame in frames:
                    for event in answer.read(frame):
                        yield event
        except ProviderError as error:
            if alone or answer.steps or not _refuses_signature(error):
                raise
            body, alone = _body(request, left_out, trusted=len(steps)) | more, True
            continue
        token = answer.token_for_the_rest()
        if token is None or token == body.get("continuation_token"):
            break
        yield answer.usage  # paid for, also when the rest never comes
        body["continuation_token"] = token
    for event in answer.finish(alone):
        yield event


def _first_trusted(steps: list[Step]) -> int:
    """The number of the first answer that may go back as it came. What was refused once would be refused again."""
    return max((number for number, step in enumerate(steps) if step.replay and step.replay["alone"]), default=0)


def _refuses_signature(error: ProviderError) -> bool:
    return error.status == 400 and "signature" in error.detail.lower()


def _url(target: Target, path: str) -> str:
    """Google has two versions, and each does a part of what is needed. People paste the address with either."""
    return f"{target.base_url.rstrip('/').removesuffix('/v1').removesuffix('/v1beta')}/{path}"


def _headers(target: Target, more: dict[str, str] | None = None) -> httpx2.Headers:
    """A header the person set for this connection wins."""
    headers = httpx2.Headers(more)
    if target.key:
        headers["x-goog-api-key"] = target.key
    headers.update(target.headers)
    return headers


def _quirk_of(error: ProviderError, request: Request) -> str | None:
    """When Google refuses a level of thinking, only its sentence says so."""
    if "thinking" in error.detail.lower():
        return "reasoning"
    words = re.split(r"\W+", (error.param or "").lower())
    return next((QUIRKS.get(word, word) for word in words if word in QUIRKS or word in request.params), None)


# ---- what goes out ----


def _body(request: Request, left_out: frozenset[str], trusted: int) -> dict:
    """Without `store: false` Google would keep the chat for weeks."""
    body = {"model": request.model.id, "stream": True, "store": False, "input": _input(request, left_out, trusted)}
    tools = [] if "tools" in left_out else _tools(request)
    config = _config(request, left_out)
    fields = {"system_instruction": request.system, "tools": tools, "generation_config": config}
    return body | {name: value for name, value in fields.items() if value}


def _tools(request: Request) -> list[dict]:
    """Sorted, so that the same tools are the same text to the cache."""
    tools = [
        {"type": "function", "name": tool.name, "description": tool.description, "parameters": tool.schema}
        for tool in sorted(request.tools, key=lambda tool: tool.name)
    ]
    return [*tools, WEB_SEARCH] if request.web_search else tools


def _config(request: Request, left_out: frozenset[str]) -> dict:
    config = {name: value for name, value in request.params.items() if name not in SAMPLING | left_out}
    if request.max_output and "max_output" not in left_out:
        config["max_output_tokens"] = request.max_output
    return config if "reasoning" in left_out else config | _thinking(request)


def _thinking(request: Request) -> dict:
    """Google has no word for off, so the lowest level stands for it. Without summaries thinking stays invisible."""
    known, effort = request.model.reasoning, request.effort
    if effort == "none":
        return {"thinking_level": known.efforts[0] if known and known.efforts else "minimal"}
    if effort is None:
        return {"thinking_summaries": "auto"} if known else {}
    level = {"thinking_level": effort} if known is None or effort in known.efforts else {}
    return level | {"thinking_summaries": "auto"}


Content = Callable[[list[Block]], list[dict]]


def _input(request: Request, left_out: frozenset[str], trusted: int) -> list[dict]:
    """The chat as one list of steps. Answers go back as they came from the one with the number `trusted` on."""
    sees = request.model.images is not False and "images" not in left_out
    content = partial(_content, sees=sees, reads_pdfs=bool(request.model.pdfs))
    steps, number = [], 0
    for turn in request.turns:
        if isinstance(turn, UserTurn):
            steps += _said("user_input", content(turn.blocks))
            continue
        for step in turn.steps:
            signed = step.replay and number >= trusted
            steps += _as_it_came(step, content) if signed else _as_text(step, content)
            number += 1
    return steps


def _said(kind: str, content: list[dict]) -> list[dict]:
    return [{"type": kind, "content": content}] if content else []


def _as_it_came(step: Step, content: Content) -> list[dict]:
    """A call that has no result would be refused, and so would every later message of this chat."""
    finished = {outcome.call_id for outcome in step.outcomes}
    steps = json.loads(step.replay["steps"])
    kept = [part for part in steps if part["type"] != "function_call" or part["id"] in finished]
    return kept + [_result(outcome, content) for outcome in step.outcomes]


def _as_text(step: Step, content: Content) -> list[dict]:
    """The calls stand on the side of the person. In its own words the model would take them for a way to write."""
    inputs = {call.id: json.dumps(call.input, ensure_ascii=False) for call in step.calls}
    told = []
    for outcome in step.outcomes:
        how = "failed with" if outcome.failed else "answered"
        about = f"[The tool {outcome.name} was called with {inputs.get(outcome.call_id)} and {how}:]"
        told += content([Text(about), *outcome.blocks])
    return _said("model_output", content([Text(step.text)])) + _said("user_input", told)


def _result(outcome: ToolOutcome, content: Content) -> dict:
    parts = content(outcome.blocks) or [_text("The tool gave no output.")]
    only_text = all(part["type"] == "text" for part in parts)
    result = {
        "type": "function_result",
        "call_id": outcome.call_id,
        "name": outcome.name,
        "result": "\n\n".join(part["text"] for part in parts) if only_text else parts,
    }
    return result | ({"is_error": True} if outcome.failed else {})


def _content(blocks: list[Block], sees: bool, reads_pdfs: bool) -> list[dict]:
    content = []
    for block in blocks:
        match block:
            case Text(text):
                content += [_text(text)] if text.strip() else []
            case Image(data, mime) if sees:
                content.append(_file("image", data, mime))
            case Image():
                content.append(_text("[a picture, which this model cannot see]"))
            case Pdf(data, name) if reads_pdfs:  # a document has no field for its name
                content += [_text(f"[File: {name}]"), _file("document", data, "application/pdf")]
            case Pdf(_, name, text):
                content.append(_text(framed(name, text)))
    return content


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _file(kind: str, data: bytes, mime: str) -> dict:
    return {"type": kind, "mime_type": mime, "data": base64.b64encode(data).decode()}


# ---- what comes back ----


async def _frames(response: httpx2.Response) -> AsyncGenerator[dict]:
    """The events of a stream up to its end. An answer in one piece is given out the same way."""
    if interaction := whole_answer(response):
        for index, step in enumerate(interaction.get("steps") or []):
            yield {"event_type": "step.start", "index": index, "step": step}
        yield {"event_type": "interaction.completed", "interaction": interaction}
        return
    async with aclosing(read_events(response)) as events:
        async for event in events:
            if frame := json_object(event.data):
                yield frame
                if frame.get("event_type") == "interaction.completed":
                    break
        await drain(events)


class _Answer:
    """One answer, put together from the events of its streams."""

    def __init__(self, target: Target):
        self.target = target
        self.steps: list[dict] = []  # the way they go back
        self.places: dict[int, int] = {}  # where a step of the current stream stands in `steps`
        self.interaction: dict | None = None  # how the current stream ended
        self.written: dict[int, str] = {}  # the arguments of calls, by place, while they are being written
        self.usage = Usage()
        self.queries: dict[str, str] = {}
        self.cited: set[str] = set()

    def begin_part(self) -> None:
        """Every stream counts its steps from 0 and has an end of its own."""
        self.places, self.interaction = {}, None

    def read(self, frame: dict) -> Iterator[Event]:
        """What one event of the stream adds. Unknown ones and pieces of unknown steps add nothing."""
        match frame:
            case {"event_type": "step.start", "index": index, "step": {"type": _} as step}:
                yield from self._begin(self._place(index, step), step)
            case {"event_type": "step.delta", "index": index, "delta": delta}:
                if index not in self.places:  # the beginning of an answer in words is sometimes left out
                    self._place(index, {"type": "model_output"})
                place = self.places[index]
                yield from self._grow(place, self.steps[place], delta)
            case {"event_type": "interaction.completed", "interaction": {"status": _} as interaction}:
                self.interaction = interaction
                self._count(interaction.get("usage") or {})
            case {"event_type": "error"}:
                raise _refused(self.target, frame)

    def token_for_the_rest(self) -> str | None:
        """None when this was all of the answer."""
        if self.interaction is None:
            raise interrupted(self.target, bool(self.steps))
        unfinished = self.interaction["status"] == "requires_continuation"
        return self.interaction.get("continuation_token") if unfinished else None

    def finish(self, alone: bool) -> Iterator[Event]:
        """The end of the answer. Calls wait until here, because one from a cut-off answer must not run."""
        status = self.interaction["status"]
        if status in FAILED:
            if self.usage != Usage():  # an answer that never began can be asked for again without a refused field
                yield self.usage
            raise _refused(self.target, self.interaction)
        calls = [self._ready(place, step) for place, step in enumerate(self.steps) if step["type"] == "function_call"]
        if status in CUT_OFF:
            reason, steps = "length", _before_the_cut(self.steps)
        else:
            reason, steps = "tools" if calls else "stop", self.steps
            yield from calls
        yield self.usage
        # As text, because Postgres sorts the keys of what it stores, and in another order it is new to the cache.
        kept = json.dumps([step for step in steps if step["type"] != "user_input"])
        yield Done(reason, {"steps": kept, "alone": alone})

    def _place(self, index: int, step: dict) -> int:
        self.places[index] = len(self.steps)
        self.steps.append(step)
        return self.places[index]

    def _begin(self, place: int, step: dict) -> Iterator[Event]:
        """Most steps begin empty, but everything can be there from the beginning."""
        match step:
            case {"type": "model_output", "content": [*parts]}:
                for part in parts:
                    yield from self._show(part)
            case {"type": "thought", "summary": [*parts]}:
                for part in parts:
                    yield from _think(place, part)
            case {"type": "function_call", "name": name}:
                step["id"] = step.get("id") or f"call_{uuid4().hex}"
                yield ToolCallStarted(step["id"], name)
            case {"type": "google_search_call"}:
                yield from self._search(step)
            case {"type": "google_search_result", "call_id": search_id}:
                yield ProviderSearch(search_id, self.queries.get(search_id, ""), done=True)

    def _grow(self, place: int, step: dict, delta: dict) -> Iterator[Event]:
        match step["type"], delta:
            case "model_output", {"type": "text" | "image"}:
                _join(step.setdefault("content", []), delta)
                yield from self._show(delta)
            case "model_output", {"type": "text_annotation" | "text_annotation_delta", "annotations": [*annotations]}:
                part = _last_text(step.setdefault("content", []))
                part["annotations"] = [*(part.get("annotations") or []), *annotations]
                yield from self._cite(annotations)
            case "thought", {"type": "thought_summary", "content": part}:
                _join(step.setdefault("summary", []), part)
                yield from _think(place, part)
            case "thought", {"type": "thought_signature", "signature": signature}:
                step["signature"] = signature
            case "function_call", {"type": "arguments_delta", "arguments": piece, **more}:
                self.written[place] = self.written.get(place, "") + piece
                step.update(more)
            case kind, {"type": same} if same == kind:
                step.update(delta)
                yield from self._search(step)

    def _show(self, part: dict) -> Iterator[Event]:
        match part:
            case {"type": "text", "text": text}:
                if text:
                    yield TextDelta(text)
                yield from self._cite(part.get("annotations") or [])
            case {"type": "image", "data": data, "mime_type": mime}:
                try:
                    yield ImageMade(base64.b64decode(data), mime)
                except (TypeError, ValueError) as error:
                    text = f"{self.target.name} sent a picture that arrived broken. Try again."
                    raise ProviderError("bad_response", text) from error

    def _cite(self, annotations: list[dict]) -> Iterator[Event]:
        pages = {note["url"]: note.get("title") or "" for note in annotations if note.get("url")}
        new = [Source(url, title) for url, title in pages.items() if url not in self.cited]
        if new:
            self.cited |= pages.keys()
            yield Sources(new)

    def _search(self, step: dict) -> Iterator[Event]:
        match step:
            case {"type": "google_search_call", "id": search_id, "arguments": {"queries": [_, *_] as queries}}:
                self.queries[search_id] = ", ".join(queries)
                yield ProviderSearch(search_id, self.queries[search_id])

    def _ready(self, place: int, step: dict) -> ToolCallReady:
        written = self.written.get(place)
        arguments = json_object(written) if written else step.get("arguments") or {}
        step["arguments"] = arguments or {}
        return ToolCallReady(step["id"], step["name"], step["arguments"], written if arguments is None else None)

    def _count(self, usage: dict) -> None:
        """Adds up, because every part of a long answer is paid for."""
        asked, tools, told, thought, cached = (
            usage.get(f"total_{name}_tokens") or 0 for name in ("input", "tool_use", "output", "thought", "cached")
        )
        before = self.usage
        self.usage = Usage(
            input=before.input + asked + tools,
            output=before.output + told + thought,
            cached=before.cached + cached,
            reasoning=before.reasoning + thought,
        )


def _refused(target: Target, frame: dict) -> ProviderError:
    """What an `error` event or an answer that failed means."""
    error = frame.get("error")
    status = STATUS.get(str(error.get("code")).lower()) if isinstance(error, dict) else None
    if status is None:
        return refusal_in_stream(target, frame)
    return refusal(target, status, {}, json.dumps(frame).encode())


def _think(place: int, part: dict) -> Iterator[Event]:
    if text := part.get("text"):
        yield ReasoningDelta(text, place)


def _last_text(parts: list[dict]) -> dict:
    if not parts or parts[-1].get("type") != "text":
        parts.append(_text(""))
    return parts[-1]


def _join(parts: list[dict], part: dict) -> None:
    """Text goes on where it stopped. Everything else is a part of its own."""
    if part.get("type") == "text":
        last = _last_text(parts)
        last["text"] = last.get("text", "") + part.get("text", "")
    else:
        parts.append(part)


def _before_the_cut(steps: list[dict]) -> list[dict]:
    """What was said, and the thinking before it. No call in it ran, and what came after the last word is not whole."""
    last = max((place for place, step in enumerate(steps) if step["type"] == "model_output"), default=-1)
    return [step for step in steps[: last + 1] if step["type"] != "function_call"]


# ---- models ----

CHAT, EMBEDDINGS = {"generateContent"}, {"embedContent", "batchEmbedContents"}


def _can_be_used(entry: Any) -> bool:
    """The list also has models that make videos or music. Those for recordings have a way of their own."""
    if not isinstance(entry, dict) or not entry.get("name"):
        return False
    return bool(_ways(entry) & (CHAT | EMBEDDINGS)) or kind_by_name(entry["name"]) == "transcription"


def _kind(entry: dict) -> str | None:
    """Some that say they can chat only make pictures or read texts aloud. Their names give them away."""
    ways = _ways(entry)
    return "embedding" if ways & EMBEDDINGS and not ways & CHAT else kind_by_name(entry["name"])


def _ways(entry: dict) -> set[str]:
    return set(entry.get("supportedGenerationMethods") or [])


def _described(entry: dict) -> ModelInfo:
    """What the list leaves open stays unset, so that the catalog can fill it in: levels of thinking, for example."""
    facts = {
        "name": entry.get("displayName"),
        "kind": _kind(entry),
        "context": entry.get("inputTokenLimit"),
        "max_output": entry.get("outputTokenLimit"),
        "reasoning": Reasoning() if entry.get("thinking") else None,
    }
    known = {name: fact for name, fact in facts.items() if fact is not None}
    return ModelInfo(id=entry["name"].removeprefix("models/"), **known)


def _vectors(target: Target, answer: Any, count: int) -> list[list[float]]:
    """With one missing, every text after it would get the vector of another."""
    entries = answer.get("embeddings") if isinstance(answer, dict) else None
    vectors = [entry["values"] for entry in entries or [] if entry.get("values")]
    if len(vectors) != count:
        text = f"{target.name} did not answer with embeddings. Pick another embedding model."
        raise ProviderError("bad_response", text)
    return vectors
