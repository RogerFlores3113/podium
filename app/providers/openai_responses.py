"""Responses, the protocol of OpenAI, Azure, xAI and Perplexity.

OpenAI's newest models only take tools and a level of thinking together here, and only here their thinking can go
back to them. It comes encrypted, because Podium does not let the provider keep the chat. So an answer is kept as
the list of items it came in, and goes back unchanged.
"""

import base64
import json
import re
from array import array
from collections.abc import AsyncGenerator, Iterator
from contextlib import AsyncExitStack, aclosing
from typing import Any

import httpx2

from app.providers.base import (
    Block,
    Done,
    Event,
    Image,
    ImageMade,
    ModelInfo,
    Pdf,
    ProviderError,
    ProviderSearch,
    ReasoningDelta,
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
    data_url,
    framed,
)
from app.providers.http import (
    bearer,
    drain,
    interrupted,
    json_object,
    open_stream,
    read_events,
    refusal_in_stream,
    whole_answer,
    without_refused,
)
from app.providers.model_lists import list_models
from app.providers.openai_chat import arguments_in, embed, knows_effort, tool_schema
from app.providers.openai_media import Media
from app.providers.profiles import responses_profile

OURS = {"model", "stream", "store", "input", "instructions", "tools"}  # never taken from settings made by hand
# Settings people know from Chat Completions, and their names here.
NAMES = dict.fromkeys(("max_tokens", "max_completion_tokens"), "max_output_tokens")
# What a refusal calls a field, and what Podium calls it.
QUIRKS = {"max_output_tokens": "max_output", "instructions": "system", "image": "images", "image_url": "images"}

CUT_OFF = {"content_filter": "filtered"}  # every other reason for an incomplete answer is some limit
THINKING = {"response.reasoning_summary_text.delta": "summary_index", "response.reasoning_text.delta": "content_index"}
ENDS = {"response.completed", "response.done", "response.incomplete", "response.failed"}


class Adapter(Media):
    def stream(self, http: httpx2.AsyncClient, target: Target, request: Request) -> AsyncGenerator[Event]:
        question = _Question(http, target, request)
        return without_refused(target.quirks.get(request.model.id, ()), question.ask, question.quirk_of)

    async def models(self, http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
        return await list_models(http, target)

    async def embed(self, http: httpx2.AsyncClient, target: Target, model: str, texts: list[str]) -> list[list[float]]:
        if not responses_profile(target.preset).packed_vectors:
            return await embed(http, target, {"model": model}, texts)
        packed = await embed(http, target, {"model": model, "encoding_format": "base64_int8"}, texts)
        return [[float(number) for number in array("b", base64.b64decode(vector))] for vector in packed]


# ---- one request ----


class _Question:
    """A request to one provider, which can be asked again without the fields it refused."""

    def __init__(self, http: httpx2.AsyncClient, target: Target, request: Request):
        self.http, self.target, self.request = http, target, request
        self.profile = responses_profile(target.preset)
        self.steps = [step for turn in request.turns if isinstance(turn, ReplyTurn) for step in turn.steps]
        self.body: dict = {}  # as it was sent last

    async def ask(self, left_out: frozenset[str]) -> AsyncGenerator[Event]:
        """When the thinking of old answers cannot be read any more, the chat goes on without it."""
        self.body, alone = self._prepare(left_out, _first_trusted(self.steps)), False
        async with AsyncExitStack() as stack:
            try:
                response = await stack.enter_async_context(self._send())
            except ProviderError as error:
                if not self._refuses_thinking(error):
                    raise
                self.body, alone = self._prepare(left_out, trusted=len(self.steps)), True
                response = await stack.enter_async_context(self._send())
            answer = _Answer(self.target)
            async with aclosing(_frames(self.target, response)) as frames:
                async for frame in frames:
                    for event in answer.read(frame):
                        yield event
        for event in answer.finish(alone):
            yield event

    def quirk_of(self, error: ProviderError) -> str | None:
        """Which of our fields was refused. None when we did not send it, or when leaving it out would not help."""
        said, field = error.detail.lower(), (error.param or "").lower()
        reasoning = self.body.get("reasoning") or {}
        if "summar" in f"{field} {said}" and "summary" in reasoning:
            return "summary"  # an account that is not verified gets none
        if "encrypted" in f"{field} {said}" and "include" in self.body:
            return "include"
        if "web_search" in f"{field} {said}" and self.request.web_search:
            return "web_search"
        first, *inner = filter(None, re.split(r"\W+", field or "none"))
        if first == "reasoning_effort" and reasoning:
            return "reasoning"
        if first == "input":
            first = next((word for word in inner if word in QUIRKS), "input")
        elif first == "tool" or (first == "tools" and not inner):  # one odd tool must not cost the others
            first = "tools"
        elif first == "tools":
            return None
        quirk = QUIRKS.get(first, first)
        return quirk if quirk in self._sent() else None

    def _sent(self) -> set[str]:
        """The names of everything in the last request that can be left out."""
        sent = {QUIRKS.get(name, name) for name in self.body.keys() - {"model", "stream", "store", "input"}}
        items = [item.get("content") or item.get("output") for item in self.body["input"]]
        parts = [part for item in items if isinstance(item, list) for part in item]
        return sent | ({"images"} if any("image_url" in part for part in parts) else set())

    def _send(self):
        url = f"{self.target.base_url}/responses"
        return open_stream(self.http, self.target, url, self.body, headers=bearer(self.target))

    def _refuses_thinking(self, error: ProviderError) -> bool:
        """After a change of the account nothing of it can be decrypted. An item may also miss the one it came with."""
        went_back = any(item["type"] == "reasoning" for item in self.body["input"])
        about_it = re.search("encrypted|'reasoning'", error.detail)
        return went_back and error.kind == "invalid_request" and bool(about_it)

    def _prepare(self, left_out: frozenset[str], trusted: int) -> dict:
        request, profile = self.request, self.profile
        as_message = profile.system_as_message or "system" in left_out
        fields: dict = {} if as_message or not request.system else {"instructions": request.system}
        if tools := self._tools(left_out):
            fields["tools"] = tools
        fields |= {name: value for name, value in self._fields(left_out).items() if self._is_wanted(name, left_out)}
        items = [_message("system", request.system)] if as_message and request.system else []
        items += self._items(left_out, trusted)
        # Without `store: false` OpenAI would keep the chat.
        return {"model": request.model.id, "stream": True, "store": False, **fields, "input": items}

    def _is_wanted(self, name: str, left_out: frozenset[str]) -> bool:
        return name not in left_out and QUIRKS.get(name, name) not in left_out

    def _tools(self, left_out: frozenset[str]) -> list[dict]:
        """Sorted, so that the same tools are the same text to the cache."""
        search = [self.profile.search] if self.request.web_search and "web_search" not in left_out else []
        if "tools" in left_out or self.request.model.tools is False:
            return search
        if search and not self.profile.search_beside_tools:  # the person asked for the web, so that comes first
            return search
        tools = [
            {
                "type": "function",
                "name": tool.name,
                "description": tool.description,
                "parameters": tool_schema(tool.schema),
                "strict": False,
            }
            for tool in sorted(self.request.tools, key=lambda tool: tool.name)
        ]
        return tools + search

    def _fields(self, left_out: frozenset[str]) -> dict:
        request, profile = self.request, self.profile
        fields: dict = {}
        if reasoning := self._reasoning(left_out):
            fields["reasoning"] = reasoning
        if profile.items_go_back and self._thinks():
            fields["include"] = ["reasoning.encrypted_content"]
        if profile.chat_id and request.cache_key:
            fields["prompt_cache_key"] = request.cache_key
        if request.max_output:
            fields["max_output_tokens"] = request.max_output
        by_hand = {name: value for name, value in request.params.items() if value is not None and name not in OURS}
        level = by_hand.pop("reasoning_effort", None)
        fields |= {NAMES.get(name, name): value for name, value in by_hand.items()}
        return fields | ({"reasoning": fields.get("reasoning", {}) | {"effort": level}} if level else {})

    def _thinks(self) -> bool:
        """The fields about thinking are refused by models that do none."""
        return self.request.model.reasoning is not None or self.request.effort not in (None, "none")

    def _reasoning(self, left_out: frozenset[str]) -> dict:
        effort = self.request.effort
        known = effort is not None and knows_effort(self.request.model, effort)
        level = {"effort": effort} if known else {}
        shows = self.profile.summaries and "summary" not in left_out and self._thinks() and level != {"effort": "none"}
        return level | ({"summary": "auto"} if shows else {})

    # ---- the chat, as items ----

    def _items(self, left_out: frozenset[str], trusted: int) -> list[dict]:
        """Answers go back as they came from the one with the number `trusted` on, the others without thinking."""
        items, number = [], 0
        for turn in self.request.turns:
            if isinstance(turn, UserTurn):
                items += _said(self._parts(turn.blocks, left_out))
                continue
            for step in turn.steps:
                kept = self._kept(step, with_thinking=number >= trusted)
                items += kept + self._results(step, kept, left_out)
                number += 1
        return items

    def _kept(self, step: Step, with_thinking: bool) -> list[dict]:
        """An answer without what would be refused: a call that has no result, and thinking that led to nothing."""
        if step.replay is None:
            items = [_message("assistant", step.text)] if step.text.strip() else []
            items += [_call(call.id, call.name, json.dumps(call.input, ensure_ascii=False)) for call in step.calls]
        elif self.profile.items_go_back:
            items = step.replay["items"]
            # Without its encrypted form the provider would look for it in its memory, which we did not let it have.
            readable = all(item.get("encrypted_content") for item in items if item["type"] == "reasoning")
            if not (with_thinking and readable):
                items = [_without_id(item) for item in items if item["type"] != "reasoning"]
        else:
            items = [_reduced(item) for item in step.replay["items"] if item["type"] in ("message", "function_call")]
        finished = {outcome.call_id for outcome in step.outcomes}
        items = [item for item in items if item["type"] != "function_call" or item["call_id"] in finished]
        while items and items[-1]["type"] == "reasoning":
            items.pop()
        return items

    def _results(self, step: Step, kept: list[dict], left_out: frozenset[str]) -> list[dict]:
        called = {item["call_id"] for item in kept if item["type"] == "function_call"}
        results, pictures = [], []
        for outcome in step.outcomes:
            if outcome.call_id not in called:
                continue
            output, others = self._output(outcome, left_out)
            results.append({"type": "function_call_output", "call_id": outcome.call_id, "output": output})
            pictures += others
        return results + _said(pictures)

    def _output(self, outcome: ToolOutcome, left_out: frozenset[str]) -> tuple[str | list[dict], list[dict]]:
        """The result of a call, and what has to follow it in a message where a result can only be text."""
        parts = self._parts(outcome.blocks, left_out)
        others = [part for part in parts if part["type"] != "input_text"]
        if others and self.profile.items_go_back:
            return parts, []
        texts = [part["text"] for part in parts if part["type"] == "input_text"]
        if others:
            texts.append("[Its pictures are in the next message.]")
            others = [_text(f"[Pictures from the tool {outcome.name}]"), *others]
        return "\n\n".join(texts) or "The tool gave no output.", others

    def _parts(self, blocks: list[Block], left_out: frozenset[str]) -> list[dict]:
        sees = self.request.model.images is not False and "images" not in left_out
        parts = []
        for block in blocks:
            match block:
                case Text(text):
                    parts += [_text(text)] if text.strip() else []
                case Image(data, mime) if sees:
                    parts.append({"type": "input_image", "image_url": data_url(data, mime)})
                case Image():
                    parts.append(_text("[a picture, which this model cannot see]"))
                case Pdf(data, name) if self.request.model.pdfs and self.profile.files:
                    url = data_url(data, "application/pdf")
                    parts.append({"type": "input_file", "filename": name, "file_data": url})
                case Pdf(_, name, text):
                    parts.append(_text(framed(name, text)))
        return parts


def _first_trusted(steps: list[Step]) -> int:
    """The number of the first answer whose thinking may go back. What was refused once would be refused again."""
    return max((number for number, step in enumerate(steps) if step.replay and step.replay["alone"]), default=0)


def _text(text: str) -> dict:
    return {"type": "input_text", "text": text}


def _message(role: str, content: str | list[dict]) -> dict:
    return {"type": "message", "role": role, "content": content}


def _said(parts: list[dict]) -> list[dict]:
    return [_message("user", parts)] if parts else []


def _call(call_id: str, name: str, arguments: str) -> dict:
    return {"type": "function_call", "call_id": call_id, "name": name, "arguments": arguments}


def _without_id(item: dict) -> dict:
    """The provider remembers which thinking belongs to an id, and refuses the one without the other."""
    return {name: value for name, value in item.items() if name != "id"}


def _reduced(item: dict) -> dict:
    """An item with only the fields that Perplexity documents for its input."""
    if item["type"] == "message":
        return _message("assistant", "".join(part.get("text") or "" for part in item.get("content") or []))
    signature = {"thought_signature": item["thought_signature"]} if item.get("thought_signature") else {}
    return _call(item["call_id"], item["name"], item["arguments"]) | signature


# ---- what comes back ----


async def _frames(target: Target, response: httpx2.Response) -> AsyncGenerator[dict]:
    """The events of a stream up to its end. An answer in one piece is given out as an end that holds everything."""
    if answer := whole_answer(response):
        yield {"type": "response.done", "response": answer}
        return
    async with aclosing(read_events(response)) as events:
        async for event in events:
            frame = json_object(event.data)
            if frame is None:
                if event.name == "error":
                    raise refusal_in_stream(target, event.data)
                continue
            kind = frame.setdefault("type", event.name)
            if kind == "error" or (frame.get("error") and kind not in ENDS):
                raise refusal_in_stream(target, frame)
            yield frame
            if kind in ENDS:
                break
        await drain(events)


class _Answer:
    """One answer, put together from the events of its stream."""

    def __init__(self, target: Target):
        self.target = target
        self.began = self.wrote = self.refused = False
        self.end: dict | None = None  # the last event
        self.items: dict[int, dict] = {}  # by their place in the answer, the way they go back
        self.started: set[str] = set()
        self.blocks: dict[tuple, int] = {}  # numbers the parts of the thinking
        self.kinds: dict[Any, str] = {}  # xAI can send the same thinking in two forms, so the first one counts
        self.queries: dict[str, str] = {}  # of the searches that have no id of their own
        self.searching: list[str] = []
        self.cited: set[str] = set()

    def read(self, frame: dict) -> Iterator[Event]:
        """What one event of the stream adds. Unknown ones add nothing."""
        self.began = True
        match frame:
            case {"type": "response.output_text.delta", "delta": text} if text:
                self.wrote = True
                yield TextDelta(text)
            case {"type": "response.refusal.delta", "delta": text} if text:
                self.wrote = self.refused = True
                yield TextDelta(text)
            case {"type": kind, "delta": text} if kind in THINKING and text:
                place = frame.get("output_index")
                if self.kinds.setdefault(place, kind) == kind:
                    yield ReasoningDelta(text, self._block(place, frame.get(THINKING[kind])))
            case {"type": "response.output_item.added", "item": {"type": _} as item}:
                yield from self._begin(item)
            case {"type": "response.output_item.done", "item": {"type": _} as item}:
                yield from self._complete(frame.get("output_index", len(self.items)), item)
            case {"type": "response.output_text.annotation.added", "annotation": {"url": _} as note}:
                yield from self._cite([note])
            case {"type": "response.reasoning.search_queries", "queries": [_, *_] as queries}:
                yield from self._search(", ".join(queries))
            case {"type": "response.reasoning.search_results", "results": results}:
                yield from self._found(results or [])
            case {"type": kind} if kind in ENDS:
                self.end = frame
                yield from self._unseen((frame.get("response") or {}).get("output") or [])

    def finish(self, alone: bool) -> Iterator[Event]:
        """The end of the answer. Calls wait until here, because one from a cut-off answer must not run."""
        if self.end is None:
            raise interrupted(self.target, self.began)
        response = self.end.get("response") or {}
        status = response.get("status")
        if self.end["type"] == "response.failed" or status in ("failed", "cancelled"):
            error = response.get("error") or self.end.get("error") or {}
            raise refusal_in_stream(self.target, {"error": error})
        items = [self.items[place] for place in sorted(self.items)]
        calls = [item for item in items if item["type"] == "function_call"]
        usage = [_usage(response["usage"])] if response.get("usage") else []
        if self.end["type"] == "response.incomplete" or status == "incomplete":
            why = (response.get("incomplete_details") or {}).get("reason")
            yield from usage
            yield Done(CUT_OFF.get(why, "length"))  # items that are not whole do not go back
            return
        yield from map(_ready, calls)
        yield from usage
        reason = "tools" if calls else "refusal" if self.refused else "stop"
        items = [] if reason == "refusal" else items
        yield Done(reason, {"items": items, "alone": alone} if items else None)

    def _begin(self, item: dict) -> Iterator[Event]:
        match item:
            case {"type": "function_call", "call_id": call_id, "name": name} if call_id not in self.started:
                self.started.add(call_id)
                yield ToolCallStarted(call_id, name)
            case {"type": "web_search_call", "id": search_id}:
                yield ProviderSearch(search_id, _query(item))

    def _complete(self, place: int, item: dict) -> Iterator[Event]:
        """`created_by` is the only field that OpenAI does not take back."""
        self.items[place] = {name: value for name, value in item.items() if name != "created_by"}
        match item:
            case {"type": "function_call", "call_id": _, "name": _}:
                yield from self._begin(item)
            case {"type": "web_search_call", "id": search_id}:
                yield ProviderSearch(search_id, _query(item), done=True)
            case {"type": "search_results"}:
                if (query := ", ".join(item.get("queries") or [])) and query not in self.queries.values():
                    yield from self._search(query)
                yield from self._found(item.get("results") or [])
            case {"type": "image_generation_call", "result": str(picture)} if picture:
                yield ImageMade(base64.b64decode(picture), f"image/{item.get('output_format') or 'png'}")
            case {"type": "message", "content": [*parts]}:
                for part in parts:
                    yield from self._cite(part.get("annotations") or [])

    def _unseen(self, output: list[dict]) -> Iterator[Event]:
        """A few servers only tell at the end what the answer consists of."""
        if self.items:
            return
        shown = self.wrote
        for place, item in enumerate(output):
            for part in item.get("content") or [] if item["type"] == "message" and not shown else []:
                kind = "refusal" if part["type"] == "refusal" else "output_text"
                delta = part.get("refusal") or part.get("text")
                yield from self.read({"type": f"response.{kind}.delta", "delta": delta})
            for index, part in enumerate(item.get("summary") or [] if item["type"] == "reasoning" else []):
                if place not in self.kinds:
                    yield ReasoningDelta(part.get("text") or "", self._block(place, index))
            yield from self._complete(place, item)

    def _block(self, *place: Any) -> int:
        return self.blocks.setdefault(place, len(self.blocks))

    def _cite(self, notes: list[dict]) -> Iterator[Event]:
        pages = {note["url"]: note.get("title") or "" for note in notes if note and note.get("url")}
        new = [Source(url, title) for url, title in pages.items() if url not in self.cited]
        if new:
            self.cited |= pages.keys()
            yield Sources(new)

    def _search(self, query: str) -> Iterator[Event]:
        """Perplexity tells what it looks for, but gives a search no id."""
        search_id = f"search_{len(self.queries)}"
        self.queries[search_id] = query
        self.searching.append(search_id)
        yield ProviderSearch(search_id, query)

    def _found(self, results: list[dict]) -> Iterator[Event]:
        for search_id in self.searching:
            yield ProviderSearch(search_id, self.queries[search_id], done=True)
        self.searching = []
        yield from self._cite(results)


def _query(item: dict) -> str:
    """What a step of a search is about. Opening a page has an address instead of a question."""
    action = item.get("action") or {}
    return action.get("query") or ", ".join(action.get("queries") or []) or action.get("url") or ""


def _ready(item: dict) -> ToolCallReady:
    """Broken arguments go back repaired, because the provider would refuse its own text."""
    written = item.get("arguments") or ""
    arguments = arguments_in(written)
    item["arguments"] = written if written and arguments is not None else "{}"
    return ToolCallReady(item["call_id"], item["name"], arguments or {}, written if arguments is None else None)


def _usage(usage: dict) -> Usage:
    asked, told = usage.get("input_tokens_details") or {}, usage.get("output_tokens_details") or {}
    cost = usage.get("cost")
    return Usage(
        input=usage.get("input_tokens") or 0,
        output=usage.get("output_tokens") or 0,
        cached=asked.get("cached_tokens") or asked.get("cache_read_input_tokens") or 0,
        cache_write=asked.get("cache_write_tokens") or asked.get("cache_creation_input_tokens") or 0,
        reasoning=told.get("reasoning_tokens") or 0,
        cost=cost.get("total_cost") if isinstance(cost, dict) else None,
    )
