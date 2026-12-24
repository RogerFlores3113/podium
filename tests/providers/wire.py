"""A model server on this computer that plays back exact bytes, for the tests of the adapters.

    async def test_text_arrives_as_it_is_written(server, http, every_way):
        server.will(sse({"choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop"}]}, "[DONE]"))
        *events, end = await collect(Adapter().stream(http, server.target(), request))
        assert text_of(events) == "Hi" and end.reason == "stop"
        assert server.received[0].json["stream"] is True

`server`, `http` and `every_way` are fixtures in conftest.py. A test that names `every_way` runs three times: with the
body in one write, in single bytes, and event by event with a short pause.
"""

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Literal

from app.providers.base import Event, ProviderError, ReasoningDelta, Target, TextDelta, ToolCallReady

Delivery = Literal["whole", "bytes", "events"]
Piece = bytes | float | asyncio.Event  # to send, seconds to wait, something to wait for

PAUSE = 0.002  # seconds between two events
KEY = "sk-test-0123456789-abcdefghij"


# ---- what the server answers ----


@dataclass(frozen=True, slots=True)
class Answer:
    """`end`: "clean" ends the body as HTTP asks for. "cut" closes the connection without that, "reset" breaks it.
    "nothing" hangs up before the first byte of an answer."""

    body: list[Piece] = field(default_factory=list)
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    wait: float = 0  # seconds before the first byte
    end: Literal["clean", "cut", "reset", "nothing"] = "clean"


NOTHING = Answer(end="nothing")


def event(data: Any, name: str | None = None) -> bytes:
    """One server-sent event, with JSON as compact as the providers send it. Texts and bytes go out as they are."""
    if not isinstance(data, str | bytes):
        data = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    data = data.encode() if isinstance(data, str) else data
    return (f"event: {name}\n".encode() if name else b"") + b"data: " + data + b"\n\n"


def sse(*events: Any, **more) -> Answer:
    """A stream of server-sent events. Bytes, waits and asyncio.Events are played as they are, the rest is JSON."""
    body = [item if isinstance(item, bytes | float | asyncio.Event) else event(item) for item in events]
    return _with_type("text/event-stream", body, more)


def ndjson(*lines: Any, **more) -> Answer:
    """A stream with one JSON object per line."""
    body = [
        item
        if isinstance(item, bytes | float | asyncio.Event)
        else json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        for item in lines
    ]
    return _with_type("application/x-ndjson", body, more)


def reply(value: Any, status: int = 200, **more) -> Answer:
    """An ordinary JSON answer, or a refusal with its status. Bytes go out as they are."""
    body = value if isinstance(value, bytes) else json.dumps(value).encode()
    return _with_type("application/json", [body], more, status=status)


def _with_type(content_type: str, body: list[Piece], more: dict, **fixed) -> Answer:
    headers = {"Content-Type": content_type, **more.pop("headers", {})}
    return Answer(body, headers=headers, **more, **fixed)


# ---- the server ----


@dataclass(frozen=True, slots=True)
class Received:
    """A request as it came in. Header names are in lower case, `path` has the query."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Any:
        return json.loads(self.body)


class ModelServer:
    """Answers requests in the order given to `will`. Paths given to `on` always get the same answer."""

    def __init__(self):
        self.received: list[Received] = []
        self.delivery: Delivery = "whole"
        self.connections = 0
        self.left = asyncio.Event()  # a client hung up before its answer was complete
        self._next: deque[Answer] = deque()
        self._always: dict[str, Answer | Callable[[Received], Answer]] = {}
        self._writers: set[asyncio.StreamWriter] = set()

    async def __aenter__(self) -> "ModelServer":
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        return self

    async def __aexit__(self, *_exc) -> None:
        self._server.close()
        for writer in self._writers:
            writer.transport.abort()
        await self._server.wait_closed()

    def will(self, *answers: Answer) -> None:
        self._next.extend(answers)

    def on(self, path: str, answer: Answer | Callable[[Received], Answer]) -> None:
        """For adapters that ask several addresses. `path` goes without the query, a function gets the request."""
        self._always[path] = answer

    def target(self, base: str = "/v1", **changes) -> Target:
        """A connection to this server. `base` is the path of its base address."""
        known = {"id": "c1", "name": "Testhost", "preset": "custom", "protocol": "openai-chat", "key": KEY}
        return Target(**known | {"base_url": self.url + base} | changes)

    @property
    def request(self) -> Received:
        """The only request so far."""
        assert len(self.received) == 1, [one.path for one in self.received]
        return self.received[0]

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self._writers.add(writer)
        with suppress(ConnectionError, asyncio.IncompleteReadError):
            while not reader.at_eof():
                request = await _read_request(reader)
                self.received.append(request)
                if not await self._play_unless_left(self._answer_to(request), reader, writer):
                    break
        writer.close()
        self._writers.discard(writer)

    def _answer_to(self, request: Received) -> Answer:
        fixed = self._always.get(request.path.partition("?")[0])
        if fixed is not None:
            return fixed(request) if callable(fixed) else fixed
        if self._next:
            return self._next.popleft()
        return reply({"error": f"The test did not say what to answer to {request.method} {request.path}"}, 418)

    async def _play_unless_left(
        self, answer: Answer, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bool:
        """Whether the connection can take another request."""
        playing = asyncio.create_task(self._play(answer, writer))
        leaving = asyncio.create_task(_hung_up(reader))
        try:
            await asyncio.wait({playing, leaving}, return_when=asyncio.FIRST_COMPLETED)
            if not playing.done():
                self.left.set()
                return False
            return await playing
        finally:
            playing.cancel()
            leaving.cancel()

    async def _play(self, answer: Answer, writer: asyncio.StreamWriter) -> bool:
        await asyncio.sleep(answer.wait)
        if answer.end == "nothing":
            return False
        head = [f"HTTP/1.1 {answer.status} Scripted", "Transfer-Encoding: chunked"]
        head += [f"{name}: {value}" for name, value in answer.headers.items()]
        writer.write("\r\n".join(head).encode() + b"\r\n\r\n")
        for piece in self._pieces(answer):
            if isinstance(piece, bytes):
                writer.write(b"%x\r\n%b\r\n" % (len(piece), piece))
                await writer.drain()
            elif isinstance(piece, asyncio.Event):
                await piece.wait()
            else:
                await asyncio.sleep(piece)
        if answer.end == "clean":
            writer.write(b"0\r\n\r\n")
            await writer.drain()
        elif answer.end == "reset":
            writer.transport.abort()
        return answer.end == "clean"

    def _pieces(self, answer: Answer) -> list[Piece]:
        """Bodies made of bytes only are cut the way the test wants. The others have a script of their own."""
        if self.delivery == "whole" or not all(isinstance(piece, bytes) for piece in answer.body):
            return [piece for piece in answer.body if piece != b""]
        body = b"".join(answer.body)
        if self.delivery == "bytes":
            return [body[index : index + 1] for index in range(len(body))]
        end = b"\n" if "ndjson" in answer.headers.get("Content-Type", "") else b"\n\n"
        events = [event + end for event in body.split(end)]
        events[-1] = events[-1].removesuffix(end)
        return [piece for event in events if event for piece in (event, PAUSE)]


async def _read_request(reader: asyncio.StreamReader) -> Received:
    head = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1")
    first, *lines = head.rstrip().split("\r\n")
    method, path, _version = first.split(" ")
    pairs = (line.partition(":") for line in lines)
    headers = {name.lower(): value.strip() for name, _, value in pairs}
    body = await reader.readexactly(int(headers.get("content-length", 0)))
    return Received(method, path, headers, body)


async def _hung_up(reader: asyncio.StreamReader) -> None:
    while not reader.at_eof():
        await asyncio.sleep(0.002)


# ---- what an adapter gives out ----


async def collect(stream: AsyncIterator[Event]) -> list[Event | ProviderError]:
    """Everything in order. When the stream fails with a ProviderError, that is the last item."""
    seen: list[Event | ProviderError] = []
    async with asyncio.timeout(5):
        try:
            async for item in stream:
                seen.append(item)
        except ProviderError as error:
            seen.append(error)
    return seen


def text_of(events: list) -> str:
    return "".join(event.text for event in events if isinstance(event, TextDelta))


def reasoning_of(events: list) -> str:
    """The thinking as it is shown, with an empty line where a new block begins."""
    blocks: dict[int, str] = {}
    for item in events:
        if isinstance(item, ReasoningDelta):
            blocks[item.block] = blocks.get(item.block, "") + item.text
    return "\n\n".join(blocks.values())


def calls_of(events: list) -> list[ToolCallReady]:
    return [event for event in events if isinstance(event, ToolCallReady)]
