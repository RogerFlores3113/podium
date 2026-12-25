"""Ollama, over its own API.

Its OpenAI-compatible door cannot say how much of a chat the model should hold in memory. Left alone, Ollama often
holds 4,096 tokens and forgets the beginning of a longer chat without telling anyone. So every request here says how
much, and asks for an error instead of a silent cut.
"""

import asyncio
import base64
import json
import re
from collections.abc import AsyncGenerator, Iterator
from contextlib import aclosing, contextmanager
from dataclasses import replace
from functools import partial
from itertools import batched
from typing import Any
from uuid import uuid4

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
    Reasoning,
    ReasoningDelta,
    Recording,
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
    WrittenDown,
    framed,
)
from app.providers.http import (
    bearer,
    drain,
    get_json,
    interrupted,
    json_object,
    open_stream,
    post_json,
    read_lines,
    refusal_in_stream,
    without_refused,
)
from app.providers.openai_media import Media

CLOUD = "ollama-cloud"  # the preset for ollama.com. Everything else is a server that somebody runs.
CLOUD_NAME = re.compile(r":(.+-)?cloud$")  # a model that a local Ollama passes on, like gpt-oss:120b-cloud
USUAL_CONTEXT = 32_768  # tokens. For a model of 8 billion parameters this takes about 5 GB of memory.
KEEP_ALIVE = "30m"  # Ollama's own 5 minutes are shorter than many a pause in a chat, and loading takes long
LOADING_SECONDS = 600.0
SHOWN_AT_ONCE = 4
EMBEDDINGS_AT_ONCE = 64
ON_THE_PROCESSOR = "A part of it did not fit on the graphics card and runs on the processor, which is slow."

# What a refusal calls a field, and what Podium calls it.
QUIRKS = {
    "tool": "tools",
    "tools": "tools",
    "image": "images",
    "images": "images",
    "vision": "images",
    "thinking": "reasoning",
}


class Adapter:
    async def stream(self, http: httpx2.AsyncClient, target: Target, request: Request) -> AsyncGenerator[Event]:
        with _in_plain_words(target, request.model.id):
            context = await _context(http, target, request.model.id, request.params)
            answers = without_refused(
                target.quirks.get(request.model.id, ()),
                lambda left_out: _answer(http, target, _body(request, left_out, context)),
                lambda error: _quirk_of(error, request),
            )
            async with aclosing(answers) as events:
                async for event in events:
                    yield event

    async def models(self, http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
        listed = await get_json(http, target, _url(target, "tags"), headers=bearer(target))
        if target.preset == CLOUD:
            await _check_key(http, target)
        loaded = await _loaded(http, target)
        entries = [entry for entry in _entries(listed) if _id_of(entry)]
        turn = asyncio.Semaphore(SHOWN_AT_ONCE)

        async def described(entry: dict) -> ModelInfo:
            async with turn:
                try:
                    shown = await _show(http, target, _id_of(entry))
                except ProviderError:  # the list itself says a little, and the other models are fine
                    shown = {}
            return _described(target, entry, shown, loaded)

        return list(await asyncio.gather(*map(described, entries)))

    async def embed(self, http: httpx2.AsyncClient, target: Target, model: str, texts: list[str]) -> list[list[float]]:
        """Ollama cuts a text that the model cannot read whole. Refusing it would cost the others their vectors."""
        vectors = []
        for group in batched(texts, EMBEDDINGS_AT_ONCE, strict=False):
            body = {"model": model, "input": group, "keep_alive": KEEP_ALIVE}
            with _in_plain_words(target, model):
                answer = await _post(http, target, "embed", body, seconds=LOADING_SECONDS)
            vectors += _vectors(target, answer, len(group))
        return vectors

    async def draw(self, http: httpx2.AsyncClient, target: Target, drawing: Drawing) -> Drawn:
        text = f"{target.name} cannot make pictures. Pick a model from another connection."
        raise ProviderError("invalid_request", text)

    async def transcribe(
        self, http: httpx2.AsyncClient, target: Target, model: str, recording: Recording
    ) -> WrittenDown:
        """At the address it copied from OpenAI, because Ollama has none of its own for this. It only reads WAV."""
        copied = replace(target, base_url=_url(target, "").removesuffix("/api/") + "/v1")
        with _in_plain_words(target, model):
            return await Media().transcribe(http, copied, model, recording)


async def load(http: httpx2.AsyncClient, target: Target, model_id: str) -> None:
    """Gets a model into memory, the same way the first message would, so that the message finds it there."""
    if _in_cloud(target, model_id):
        return
    with _in_plain_words(target, model_id):
        body = _loading(model_id, await _context(http, target, model_id, {}), {})
        await _post(http, target, "chat", body | {"stream": False, "messages": []}, seconds=LOADING_SECONDS)


# ---- asking ----


def _url(target: Target, path: str) -> str:
    """People paste the address with the end that other programs want."""
    return f"{target.base_url.rstrip('/').removesuffix('/v1').removesuffix('/api')}/api/{path}"


async def _post(http: httpx2.AsyncClient, target: Target, path: str, body: dict, **more) -> Any:
    return await post_json(http, target, _url(target, path), body, headers=bearer(target), **more)


async def _show(http: httpx2.AsyncClient, target: Target, model_id: str) -> dict:
    shown = await _post(http, target, "show", {"model": model_id})
    return shown if isinstance(shown, dict) else {}


def _in_cloud(target: Target, model_id: str) -> bool:
    return target.preset == CLOUD or CLOUD_NAME.search(model_id) is not None


@contextmanager
def _in_plain_words(target: Target, model_id: str) -> Iterator[None]:
    """Three refusals that a person can do something about, when Ollama runs on a computer of their own."""
    try:
        yield
    except ProviderError as error:
        text = None
        if error.kind == "unknown_model" and "model" in error.detail.lower():
            text = f'{target.name} does not have this model. Run "ollama pull {model_id}" there, or pick another model.'
        elif error.kind == "bad_key" and not target.key and _in_cloud(target, model_id):
            text = 'This model runs in Ollama\'s cloud. Run "ollama signin" in a terminal, then try again.'
        elif "requires more system memory" in error.detail:
            text = "This model needs more memory than its computer has free. Close other programs there, "
            text += "or pick a smaller model."
        if text is None or target.preset == CLOUD:
            raise
        raise ProviderError(error.kind, text, error.detail, status=error.status) from error


def _quirk_of(error: ProviderError, request: Request) -> str | None:
    """Ollama says: "llama3.2" does not support thinking."""
    field = (error.param or "").lower()
    return QUIRKS.get(field) or (field if field in request.params else None)


# ---- how much of the chat the model holds ----


async def _context(http: httpx2.AsyncClient, target: Target, model_id: str, params: dict) -> int | None:
    """The size to ask for. None where Ollama already has one: from the person, or in its cloud the largest.

    A model is loaded again whenever this number changes, so it must not depend on the length of the chat.
    """
    chosen = params.get("num_ctx") or target.options.get("num_ctx")
    if chosen or _in_cloud(target, model_id):
        return chosen
    shown = await _show(http, target, model_id)
    return None if _set_in_ollama(shown) else _usual(_longest(shown))


def _set_in_ollama(shown: dict) -> int | None:
    """What the person chose in Ollama's settings or for this model. Older versions only tell the second."""
    in_modelfile = re.search(r"^num_ctx\s+(\d+)", shown.get("parameters") or "", re.MULTILINE)
    return shown.get("serving_context_length") or (int(in_modelfile[1]) if in_modelfile else None)


def _longest(shown: dict) -> int | None:
    """What the model was made for."""
    facts = shown.get("model_info") or {}
    return facts.get(f"{facts.get('general.architecture')}.context_length")


def _usual(longest: int | None) -> int:
    return min(longest or USUAL_CONTEXT, USUAL_CONTEXT)


# ---- what goes out ----


def _loading(model_id: str, context: int | None, params: dict) -> dict:
    """The part that decides how a model is loaded. When it changes, Ollama loads the model again."""
    options = ({"num_ctx": context} if context else {}) | params
    body = {"model": model_id, "keep_alive": KEEP_ALIVE, "shift": False}
    return body | ({"options": options} if options else {})


def _body(request: Request, left_out: frozenset[str], context: int | None) -> dict:
    """Without `truncate` and `shift` Ollama says when a chat is too long. With them it forgets the oldest messages."""
    params = {name: value for name, value in request.params.items() if name not in left_out | {"num_ctx"}}
    if request.max_output and "max_output" not in left_out:
        params["num_predict"] = request.max_output
    body = _loading(request.model.id, context, params)
    body |= {"stream": True, "truncate": False, "messages": _messages(request, left_out)}
    if request.effort is not None and "reasoning" not in left_out:
        body["think"] = _think(request)
    if request.tools and "tools" not in left_out:  # sorted, so that the same tools are the same text to the cache
        body["tools"] = [_tool(tool) for tool in sorted(request.tools, key=lambda tool: tool.name)]
    return body


def _think(request: Request) -> bool | str:
    """Off is always understood. A level only by the models that have it, for the others there is on."""
    if request.effort == "none":
        return False
    known = request.model.reasoning
    return request.effort if known and request.effort in known.efforts else True


def _tool(tool: ToolSpec) -> dict:
    function = {"name": tool.name, "description": tool.description, "parameters": tool.schema}
    return {"type": "function", "function": function}


def _messages(request: Request, left_out: frozenset[str]) -> list[dict]:
    content = partial(_content, sees=request.model.images is not False and "images" not in left_out)
    messages = [{"role": "system", "content": request.system}] if request.system else []
    for turn in request.turns:
        if isinstance(turn, UserTurn):
            said = content(turn.blocks)
            messages += [{"role": "user", **said}] if any(said.values()) else []
            continue
        for step in turn.steps:
            messages += _said(step)
            messages += [_result(outcome, content(outcome.blocks)) for outcome in step.outcomes]
    return messages


def _said(step: Step) -> list[dict]:
    """The answer of the model. A call that has no result is left out, because the model would wait for it."""
    replay, finished = step.replay or {}, {outcome.call_id for outcome in step.outcomes}
    message = {"role": "assistant", "content": step.text}
    if thinking := replay.get("thinking"):
        message["thinking"] = thinking
    inputs = {call.id: call.input for call in step.calls} | json.loads(replay.get("inputs", "{}"))
    calls = [
        {"id": call.id, "function": {"name": call.name, "arguments": inputs[call.id]}}
        for call in step.calls
        if call.id in finished
    ]
    if calls:
        message["tool_calls"] = calls
    return [message] if step.text or calls else []


def _result(outcome: ToolOutcome, content: dict) -> dict:
    if not any(content.values()):
        content = {"content": "The tool gave no output."}
    return {"role": "tool", "tool_name": outcome.name, "tool_call_id": outcome.call_id, **content}


def _content(blocks: list[Block], sees: bool) -> dict:
    """The text in one piece, and the pictures beside it. Ollama reads no PDF, so that goes as its text."""
    texts, images = [], []
    for block in blocks:
        match block:
            case Text(text):
                texts += [text] if text.strip() else []
            case Image(data) if sees:
                images.append(base64.b64encode(data).decode())
            case Image():
                texts.append("[a picture, which this model cannot see]")
            case Pdf(_, name, text):
                texts.append(framed(name, text))
    return {"content": "\n\n".join(texts)} | ({"images": images} if images else {})


# ---- what comes back ----


async def _answer(http: httpx2.AsyncClient, target: Target, body: dict) -> AsyncGenerator[Event]:
    answer = _Answer()
    async with (
        open_stream(http, target, _url(target, "chat"), body, headers=bearer(target)) as response,
        aclosing(read_lines(response)) as lines,
    ):
        async for line in lines:
            frame = json_object(line)
            if frame is None:
                continue
            if frame.get("error"):
                raise refusal_in_stream(target, frame)
            for event in answer.read(frame):
                yield event
            if frame.get("done"):
                break
        await drain(lines)
    if answer.end is None:
        raise interrupted(target, answer.began)
    for event in answer.finish():
        yield event


class _Answer:
    """One answer, put together from the lines of its stream."""

    def __init__(self):
        self.thinking = ""
        self.calls: list[ToolCallReady] = []
        self.began = False
        self.end: dict | None = None  # the last line, which has the numbers

    def read(self, frame: dict) -> Iterator[Event]:
        """What one line adds. A last line that gives no reason comes from a model that crashed, so it ends nothing."""
        message = frame.get("message") or {}
        if thinking := message.get("thinking"):
            self.thinking += thinking
            yield ReasoningDelta(thinking)
        if text := message.get("content"):
            yield TextDelta(text)
        for call in message.get("tool_calls") or []:
            self.calls.append(_ready(call))
            yield ToolCallStarted(self.calls[-1].id, self.calls[-1].name)
        self.began = self.began or bool(thinking or text or self.calls)
        if frame.get("done") and frame.get("done_reason"):
            self.end = frame

    def finish(self) -> Iterator[Event]:
        """The end of the answer. Calls wait until here, because one from a cut-off answer must not run."""
        cut_off = self.end["done_reason"] == "length"
        calls = [] if cut_off else self.calls
        yield from calls
        yield Usage(
            input=self.end.get("prompt_eval_count") or 0,  # the cached part included
            output=self.end.get("eval_count") or 0,
            cached=self.end.get("prompt_eval_cached_count") or 0,
        )
        reason = "length" if cut_off else "tools" if calls else "stop"
        yield Done(reason, self._replay() if calls else None)

    def _replay(self) -> dict:
        """The thinking behind the calls, and their arguments.

        Those are text, because Postgres sorts the keys of what it stores. In another order Ollama would have to
        read the whole chat again.
        """
        return {"thinking": self.thinking, "inputs": json.dumps({call.id: call.input for call in self.calls})}


def _ready(call: dict) -> ToolCallReady:
    """Older versions give no id. Arguments are an object here, and not JSON as a text."""
    function = call.get("function") or {}
    arguments = function.get("arguments") or {}
    call_id, name = call.get("id") or f"call_{uuid4().hex}", function.get("name") or ""
    if isinstance(arguments, dict):
        return ToolCallReady(call_id, name, arguments)
    return ToolCallReady(call_id, name, {}, broken=str(arguments))


# ---- models ----


async def _loaded(http: httpx2.AsyncClient, target: Target) -> dict[str, dict] | None:
    """What is in memory now, by name. None when nobody says so, as in the cloud."""
    if target.preset == CLOUD:
        return None
    try:
        running = await get_json(http, target, _url(target, "ps"), headers=bearer(target))
    except ProviderError:
        return None
    return {_full_name(_id_of(entry)): entry for entry in _entries(running)}


async def _check_key(http: httpx2.AsyncClient, target: Target) -> None:
    """Anyone may read the list of the cloud. The balance is only told to a good key."""
    try:
        await get_json(http, target, _url(target, "balance"), headers=bearer(target))
    except ProviderError as error:
        if error.kind == "bad_key":
            raise


def _entries(answer: Any) -> list[dict]:
    entries = answer.get("models") if isinstance(answer, dict) else None
    return [entry for entry in entries or [] if isinstance(entry, dict)]


def _id_of(entry: dict) -> str:
    return entry.get("model") or entry.get("name") or ""


def _full_name(model_id: str) -> str:
    """Ollama leaves out the usual tag in some places and not in others."""
    return model_id if ":" in model_id.rpartition("/")[2] else f"{model_id}:latest"


def _described(target: Target, entry: dict, shown: dict, loaded: dict[str, dict] | None) -> ModelInfo:
    """What nobody says stays unset, so that the catalog can fill it in. Old versions do not name abilities."""
    model_id = _id_of(entry)
    can = shown.get("capabilities") or entry.get("capabilities")
    longest = _longest(shown) or (entry.get("details") or {}).get("context_length")
    known = {
        "kind": _kind(can) if can else "chat",
        "context": _held(target, model_id, shown, longest),
        "pdfs": False,
        "size": entry.get("size") or None,
    }
    if can:
        known |= {"images": "vision" in can, "tools": "tools" in can, "transcribes": "audio" in can}
    if can and "thinking" in can:
        known["reasoning"] = _reasoning(shown.get("thinking"))
    if loaded is not None and not _in_cloud(target, model_id):
        running = loaded.get(_full_name(model_id))
        known |= {"loaded": running is not None, "note": _note(running or {})}
    return ModelInfo(id=model_id, **{name: value for name, value in known.items() if value is not None})


def _kind(can: list[str]) -> str:
    """Models that make pictures can be in its library, but Ollama itself refuses to run them."""
    kinds = {"completion": "chat", "embedding": "embedding", "audio": "transcription"}
    return next((kind for ability, kind in kinds.items() if ability in can), "other")


def _held(target: Target, model_id: str, shown: dict, longest: int | None) -> int | None:
    """How much of a chat fits, which is what counts for the person. The model itself could often do more."""
    usual = longest if _in_cloud(target, model_id) else _set_in_ollama(shown) or _usual(longest)
    held = target.options.get("num_ctx") or usual
    return min(held, longest or held) if held else None


def _reasoning(thinking: dict | None) -> Reasoning | None:
    """Ollama lists what a model takes: levels, true for on and false for off. Old versions list nothing."""
    if not thinking:
        return Reasoning(can_turn_off=True)
    values, usual = thinking.get("values") or [], thinking.get("default")
    if values == [False]:
        return None
    efforts = [value for value in values if isinstance(value, str)]
    return Reasoning(efforts=efforts, default=usual if usual in efforts else None, can_turn_off=False in values)


def _note(running: dict) -> str:
    """Without a graphics card there is nothing to say: then all of it runs on the processor."""
    return ON_THE_PROCESSOR if 0 < (running.get("size_vram") or 0) < (running.get("size") or 0) else ""


def _vectors(target: Target, answer: Any, count: int) -> list[list[float]]:
    """With one missing, every text after it would get the vector of another."""
    vectors = answer.get("embeddings") if isinstance(answer, dict) else None
    if not vectors or len(vectors) != count or not all(vectors):
        text = f"{target.name} did not answer with embeddings. Pick another embedding model."
        raise ProviderError("bad_response", text)
    return vectors
