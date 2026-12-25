"""One reply: ask the model, run the tools it calls, ask again, until it has answered."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, replace
from functools import partial

from app.db import now
from app.errors import Problem
from app.models import Message
from app.providers import adapter_for
from app.providers.base import (
    Done,
    ImageMade,
    Learned,
    ModelInfo,
    ProviderError,
    ProviderSearch,
    ReasoningDelta,
    ReplyTurn,
    Request,
    Sources,
    Step,
    Target,
    Text,
    TextDelta,
    ToolCall,
    ToolCallReady,
    ToolCallStarted,
    ToolOutcome,
    ToolSpec,
    Usage,
)
from app.runs import context, tokens
from app.runs.feed import Feed
from app.runs.parts import complete, message_out, settled, storable
from app.runtime import Runtime
from app.services import connections, files
from app.services.usage import cost_of
from app.tools.base import Declined, Tool, ToolContext, ToolFailed, ToolResult

logger = logging.getLogger(__name__)

MAX_STEPS = 60  # tool rounds in one reply, against a model that never stops calling
MAX_RESULT = 60_000  # characters of a tool result the model gets to read
MAX_LENGTH = 3_000_000  # characters of one reply. No model means to write that much
SHRINK = 0.6  # when the model says the chat is too long for it, try again with this much
CUT_OFF = "The tool was cut off before it was done. It may have done some of its work."
CRASHED = "Something went wrong inside Podium. The log has the details."


@dataclass(slots=True)
class Brief:
    """Everything a reply needs that was decided before the model is asked."""

    target: Target
    model: ModelInfo
    effort: str | None
    system: str
    turns: list
    before: list[dict]  # the parts of all messages these turns are made of
    tools: list[Tool]
    provider_search: bool
    params: dict
    context_limit: int | None = None  # the person's own, for example to save tokens


class Reply:
    """`prepare` collects the brief. `ask` puts the tool call at a part index before the person: yes or no."""

    def __init__(
        self,
        runtime: Runtime,
        message: Message,
        feed: Feed,
        prepare: Callable[[], Awaitable[Brief]],
        ask: Callable[[int, Tool], Awaitable[bool]],
    ):
        self.runtime = runtime
        self.message = message
        self.feed = feed
        self.dirty = False
        self.brief: Brief | None = None
        self._prepare = prepare
        self._ask_person = ask
        self._replays: list = []
        self._usage = Usage()
        self._held = 0  # tokens the model held after its last answer
        self._cost: float | None = None
        self._began = time.perf_counter()
        self._first_token: float | None = None
        self._writing = 0.0  # seconds the model spent writing, for tokens per second
        self._written = 0  # tokens it wrote in that time
        self._half = ""  # of a character that came in two pieces
        self._length = 0  # characters written so far
        self._thinking: _Thinking | None = None
        self._unfinished: list[int] = []  # parts of calls the model is still writing

    # ---- the whole reply ----

    async def make(self) -> None:
        """Fills the message and sets its final status. Never raises, also not when stopped."""
        status, error = "complete", None
        try:
            await self._loop()
        except asyncio.CancelledError as cancelled:
            asyncio.current_task().uncancel()  # so the ending can still be saved
            status = cancelled.args[0] if cancelled.args else "stopped"
        except (ProviderError, Problem) as failure:
            status, error = "error", failure.as_dict()
        except Exception:
            logger.exception("A reply failed")
            status, error = "error", {"kind": "crash", "message": CRASHED, "detail": ""}
        self.end(status, error)

    async def _loop(self) -> None:
        self.brief = await self._prepare()
        steps: list[Step] = []
        turns = self.brief.turns
        for number in range(MAX_STEPS):
            done, calls, text = await self._ask_model(turns, number)
            if not calls and done.reason != "pause":
                self._explain(done.reason)
                return
            outcomes = await self._run_tools(calls, turns)
            steps.append(Step(text, [call.call for call in calls], outcomes, done.replay))
            turns = [*self.brief.turns, ReplyTurn(steps)]
        self._notice("steps", f"Podium stopped after {MAX_STEPS} rounds of tools.")

    # ---- one answer of the model ----

    async def _ask_model(self, turns: list, number: int) -> tuple[Done, list["_Call"], str]:
        """Asks once, or again with less of the chat when the model says it is too long."""
        room = self._room()
        for attempt in range(4):
            fitted = context.fit(turns, room)
            if fitted.left_out and number == 0:
                self._tell_left_out(fitted.left_out)
            try:
                return await self._stream(fitted.turns, number)
            except ProviderError as error:
                if error.kind != "context_too_long" or attempt == 3 or self._wrote(number):
                    raise
                room = int(sum(tokens.of_turn(turn) for turn in fitted.turns) * SHRINK)
        raise AssertionError("unreachable")

    async def _stream(self, turns: list, number: int) -> tuple[Done, list["_Call"], str]:
        brief = self.brief
        request = Request(
            model=brief.model,
            system=brief.system,
            turns=turns,
            tools=self._specs(),
            effort=brief.effort,
            web_search=brief.provider_search,
            params=brief.params,
            cache_key=str(self.message.conversation_id),
        )
        calls: list[_Call] = []
        usage, wrote_since = Usage(), None
        stream = adapter_for(brief.target.protocol).stream(self.runtime.http, brief.target, request)
        try:
            async with aclosing(stream) as events:
                async for event in events:
                    match event:
                        case TextDelta(text):
                            wrote_since = wrote_since or self._mark_first_token()
                            self._add_text("text", text, number)
                        case ReasoningDelta(text, block):
                            wrote_since = wrote_since or self._mark_first_token()
                            self._add_reasoning(text, block, number)
                        case ToolCallStarted(id, name):
                            wrote_since = wrote_since or time.perf_counter()
                            self._start_call(id, name, number)
                        case ToolCallReady() as call:
                            calls.append(self._complete_call(call, number))
                        case ProviderSearch(id, query, done):
                            self._show_search(id, query, done, number)
                        case Sources(items):
                            self._add_sources(items)
                        case ImageMade(data, mime):
                            await self._keep_image(data, mime)
                        case Usage() as latest:
                            usage = latest
                        case Learned(quirk):
                            learned = connections.remember_quirk(
                                self.runtime.db, brief.target.id, brief.model.id, quirk
                            )
                            self.runtime.jobs.soon(learned)
                        case Done() as done:
                            self._end_thinking()
                            self._replays.append(done.replay)
                            written = [part["text"] for part in self._parts_of(number) if part["type"] == "text"]
                            return done, calls, "\n\n".join(written)
        finally:  # a reply that was stopped or broke off has to be paid as well
            self._count(usage, wrote_since, number)
        raise ProviderError("interrupted", f"The connection to {brief.target.name} ended before the reply did.")

    def _specs(self) -> list[ToolSpec]:
        if self.brief.model.tools is False:
            return []
        return [ToolSpec(tool.name, tool.description, tool.schema) for tool in self.brief.tools]

    def _room(self) -> int | None:
        brief = self.brief
        return context.room_for_turns(brief.model, brief.system, self._specs(), brief.context_limit)

    # ---- tools ----

    async def _run_tools(self, calls: list["_Call"], turns: list) -> list[ToolOutcome]:
        """`turns` is what the model had read when it made the calls."""
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(self._run_tool(call, turns)) for call in calls]
        return [task.result() for task in tasks]

    async def _run_tool(self, call: "_Call", turns: list) -> ToolOutcome:
        ready = call.ready
        tool = next((tool for tool in self.brief.tools if tool.name == ready.name), None)
        if tool is None:
            return self._end_call(call, "error", ToolResult(f"There is no tool named {ready.name}.", failed=True))
        if ready.broken is not None:
            text = f"The arguments were not a JSON object, so the tool did not run: {ready.broken[:500]}"
            return self._end_call(call, "error", ToolResult(text, failed=True))
        try:
            await self._get_yes(call, tool)
            result = await self._try_tool(tool, call, turns)
        except Declined:
            return self._end_call(call, "denied", ToolResult(context.DECLINED, failed=True))
        ms = round((time.perf_counter() - call.began) * 1000)
        return self._end_call(call, "error" if result.failed else "done", result, ms)

    async def _get_yes(self, call: "_Call", tool: Tool, why: str = "") -> None:
        """Raises Declined. The person sees the tool that is about to run, which is not always the one called."""
        always = tool.allow_always is not None
        shown = {"title": tool.title, "server": tool.server, "can_allow_always": always, "why": why}
        if tool.rule == "ask":
            self._set_part(call.index, status="approval", **shown)
            if not await self._ask_person(call.index, tool):
                raise Declined
            call.agreed = True
        self._set_part(call.index, status="running", **shown)
        call.began = time.perf_counter()

    async def _confirm(self, call: "_Call", tool: Tool, why: str) -> None:
        if not call.agreed:
            await self._get_yes(call, replace(tool, rule="ask", allow_always=None), why)

    async def _try_tool(self, tool: Tool, call: "_Call", turns: list) -> ToolResult:
        about = ToolContext(
            runtime=self.runtime,
            user_id=self.message.user_id,
            chat_id=self.message.conversation_id,
            message_id=self.message.id,
            call_id=call.ready.id,
            progress=lambda line: self._set_part(call.index, progress=line),
            ask_for=partial(self._get_yes, call),
            confirm=partial(self._confirm, call, tool),
            heard=partial(context.heard, self.brief.before + self.parts, turns),
        )
        try:
            return await tool.run(about, call.ready.input)
        except Declined:
            raise
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            return ToolResult(CUT_OFF, failed=True)  # something inside the tool ended, not this reply
        except ToolFailed as error:
            return ToolResult(str(error), failed=True)
        except Exception as error:
            logger.exception("The tool %s crashed", tool.name)
            return ToolResult(f"The tool crashed ({type(error).__name__}).", failed=True)

    def _end_call(self, call: "_Call", status: str, result: ToolResult, ms: int | None = None) -> ToolOutcome:
        text = storable(result.text)
        if len(text) > MAX_RESULT:
            text = f"{text[:MAX_RESULT]}\n[Cut here: {len(text) - MAX_RESULT} more characters]"
        self._set_part(
            call.index,
            status=status,
            progress=None,
            output=text,
            data=result.data,
            files=[files.as_part(file) for file in result.files],
            sources=[{"url": source.url, "title": source.title} for source in result.sources],
            ms=ms,
        )
        return ToolOutcome(call.ready.id, call.ready.name, [Text(text), *result.images], result.failed)

    # ---- parts ----

    @property
    def parts(self) -> list[dict]:
        return self.message.parts

    def _parts_of(self, number: int) -> list[dict]:
        return [part for part in self.parts if part.get("step") == number]

    def _wrote(self, number: int) -> bool:
        return any(part["type"] in ("text", "reasoning", "tool") for part in self._parts_of(number))

    def _add_part(self, part: dict) -> int:
        self._end_thinking()
        part = complete(storable(part))
        self.parts.append(part)
        self.dirty = True
        index = len(self.parts) - 1
        self.feed.send({"type": "part", "id": str(self.message.id), "index": index, "part": part})
        return index

    def _set_part(self, index: int, **changes) -> None:
        self.parts[index] = self.parts[index] | storable(changes)
        self.dirty = True
        frame = {"type": "part", "id": str(self.message.id), "index": index, "part": self.parts[index]}
        self.feed.send(frame)

    def _add_text(self, kind: str, text: str, number: int) -> None:
        if not (text := self._whole(text)):
            return
        last = self.parts[-1] if self.parts else None
        if not last or last["type"] != kind or last["step"] != number:
            if not text.strip():  # models like to begin with line breaks
                return
            self._add_part({"type": kind, "text": "", "step": number})
            last = self.parts[-1]
            text = text.lstrip("\n")
        last["text"] += text
        self.dirty = True
        self.feed.text(self.message.id, len(self.parts) - 1, text)

    def _whole(self, text: str) -> str:
        """Some servers cut a character that has two halves, such as an emoji, and send one after the other."""
        self._length += len(text)
        if self._length > MAX_LENGTH:
            raise ProviderError("bad_response", "The model did not stop writing, so Podium ended this reply.")
        text, self._half = self._half + text, ""
        if "\ud800" <= text[-1:] <= "\udbff":
            text, self._half = text[:-1], text[-1]
        return storable(text)

    def _add_reasoning(self, text: str, block: int, number: int) -> None:
        if self._thinking and block != self._thinking.block:
            self._thinking.block = block
            text = "\n\n" + text
        self._add_text("reasoning", text, number)
        if self._thinking is None and self.parts and self.parts[-1]["type"] == "reasoning":
            self._thinking = _Thinking(len(self.parts) - 1, block, time.perf_counter())

    def _end_thinking(self) -> None:
        if thinking := self._thinking:
            self._thinking = None
            self._set_part(thinking.index, ms=round((time.perf_counter() - thinking.since) * 1000))

    def _start_call(self, call_id: str, name: str, number: int) -> int:
        tool = next((tool for tool in self.brief.tools if tool.name == name), None)
        index = self._add_part(
            {
                "type": "tool",
                "id": call_id,
                "name": name,
                "title": tool.title if tool else name,
                "server": tool.server if tool else None,
                "input": {},
                "status": "pending",
                "can_allow_always": bool(tool and tool.allow_always),
                "step": number,
            }
        )
        self._unfinished.append(index)
        return index

    def _complete_call(self, ready: ToolCallReady, number: int) -> "_Call":
        """Goes by the order of the calls as well as their ids, because some servers repeat an id."""
        begun = [n for n in self._unfinished if self.parts[n]["id"] == ready.id and self.parts[n]["step"] == number]
        index = begun[0] if begun else None
        if index is None:
            index = self._start_call(ready.id, ready.name, number)
        self._unfinished.remove(index)
        self._set_part(index, input=ready.input)
        return _Call(ready, index)

    def _show_search(self, search_id: str, query: str, done: bool, number: int) -> None:
        """A search the provider ran looks like any other tool step, but is not sent back as one."""
        status = "done" if done else "running"
        index = next(
            (n for n, part in enumerate(self.parts) if part["type"] == "search" and part["id"] == search_id), None
        )
        if index is None:
            self._add_part({"type": "search", "id": search_id, "query": query, "status": status, "step": number})
        else:
            self._set_part(index, query=query or self.parts[index]["query"], status=status)

    def _add_sources(self, items: list) -> None:
        links = [{"url": item.url, "title": item.title} for item in items]
        index = next((n for n, part in enumerate(self.parts) if part["type"] == "sources"), None)
        if index is None:
            self._add_part({"type": "sources", "items": links})
            return
        known = {link["url"] for link in self.parts[index]["items"]}
        self._set_part(index, items=self.parts[index]["items"] + [link for link in links if link["url"] not in known])

    async def _keep_image(self, data: bytes, mime: str) -> None:
        name = f"picture.{mime.rpartition('/')[2]}"
        file = await files.keep(self.runtime, self.message.user_id, self.message.conversation_id, name, mime, data)
        self._add_part(files.as_part(file))

    def _notice(self, kind: str, text: str) -> None:
        self._add_part({"type": "notice", "kind": kind, "text": text})

    def _tell_left_out(self, count: int) -> None:
        text = f"This chat is longer than {self.brief.model.name or self.brief.model.id} can read. "
        text += f"It did not see the first {count} messages."
        told = (n for n, part in enumerate(self.parts) if part["type"] == "notice" and part["kind"] == "left_out")
        if (index := next(told, None)) is None:
            self._notice("left_out", text)
        else:  # the model could read even less than expected
            self._set_part(index, text=text)

    def _explain(self, reason: str) -> None:
        texts = {
            "length": "The reply reached the length limit of this model.",
            "refusal": "The model declined to answer.",
            "filtered": "The provider's filter stopped this reply.",
        }
        if reason in texts:
            self._notice(reason, texts[reason])
        elif all(part["type"] == "reasoning" for part in self.parts):
            self._notice("empty", "The model gave an empty answer. Try again.")

    # ---- counting ----

    def _mark_first_token(self) -> float:
        moment = time.perf_counter()
        self._first_token = self._first_token or moment
        return moment

    def _count(self, usage: Usage, wrote_since: float | None, number: int) -> None:
        if wrote_since is not None:
            self._writing += time.perf_counter() - wrote_since
            thought_openly = any(part["type"] == "reasoning" for part in self._parts_of(number))
            self._written += usage.output - (0 if thought_openly else usage.reasoning)
        total = self._usage
        self._usage = Usage(
            input=total.input + usage.input,
            output=total.output + usage.output,
            cached=total.cached + usage.cached,
            cache_write=total.cache_write + usage.cache_write,
            reasoning=total.reasoning + usage.reasoning,
        )
        self._held = usage.input + usage.output or self._held
        cost = cost_of(self.brief.model, usage)
        if cost is not None:
            self._cost = (self._cost or 0) + cost

    def _usage_out(self) -> dict | None:
        usage = self._usage
        if not (usage.input or usage.output):
            return None
        return {
            "input": usage.input,
            "output": usage.output,
            "cached": usage.cached,
            "reasoning": usage.reasoning,
            "context": self._held,
            "cost": self._cost,
            "ttft_ms": round((self._first_token - self._began) * 1000) if self._first_token else None,
            "ms": round((time.perf_counter() - self._began) * 1000),
            "tps": round(self._written / self._writing, 1) if self._writing > 0.05 else None,
        }

    # ---- the end ----

    def end(self, status: str, error: dict | None = None) -> None:
        """Settles the message. Does nothing when that has happened."""
        message = self.message
        if message.status != "running":
            return
        self._end_thinking()
        # A call the model had not finished writing never happened.
        message.parts = settled([part for index, part in enumerate(message.parts) if index not in self._unfinished])
        message.status = status
        message.error = storable(error)
        message.usage = self._usage_out()
        if self.brief and any(replay is not None for replay in self._replays):
            author = context.author_of(self.brief.target, self.brief.model)
            message.replay = storable({"author": author, "steps": self._replays})
        message.finished_at = now()
        self.dirty = True
        self.feed.send({"type": "message", "message": message_out(message)})


@dataclass(slots=True)
class _Thinking:
    index: int  # of its part
    block: int
    since: float


@dataclass(slots=True)
class _Call:
    ready: ToolCallReady
    index: int  # of its part
    began: float = 0.0  # when it ran, without the time the person took to agree
    agreed: bool = False  # the person said yes to it

    @property
    def call(self) -> ToolCall:
        return ToolCall(self.ready.id, self.ready.name, self.ready.input)
