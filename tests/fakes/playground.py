"""A provider that only pretends: an OpenAI-compatible server whose models say the same every time.

    python -m tests.fakes.playground --port 8199 --delay 4

The model decides what comes back, and a last message like "fail 429", "wait 2" or "say hello" steers it.
Tests in a browser, measurements and screenshots run against it.
"""

import argparse
import asyncio
import hashlib
import json
import re
import time
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

LONG = (Path(__file__).parent / "long_reply.md").read_text()
SHORT = "Sure. The short version: **keep the queue bounded** and let the producer wait when it is full."
THOUGHT = (
    "The question is about load. A pool with a fixed size blocks as soon as every thread waits.\n\n"
    "So the limit has to move to the place where work is accepted. I should show that first, "
    "then say what it costs.\n\n"
)
MODELS = {
    "quick-1": "Quick 1",
    "writer-1": "Writer 1",
    "thinker-1": "Thinker 1",
    "worker-1": "Worker 1",
    "embed-1": "Embed 1",
}


def tokens(text: str) -> list[str]:
    """Pieces of about four letters, the way models send them."""
    return re.findall(r"\s*\S{1,5}|\s+", text)


class Playground:
    def __init__(self, delay: float):
        self.delay = delay  # seconds between two tokens
        self.seen: list[dict] = []  # every request, newest last
        self.left: list[float] = []  # when streams ended because nobody listened any more

    async def models(self, _request: Request) -> Response:
        return JSONResponse({"object": "list", "data": [{"id": id, "name": name} for id, name in MODELS.items()]})

    async def embeddings(self, request: Request) -> Response:
        body = await request.json()
        texts = [body["input"]] if isinstance(body["input"], str) else body["input"]
        data = [{"index": index, "embedding": _embedding(text)} for index, text in enumerate(texts)]
        return JSONResponse({"data": data, "usage": {"prompt_tokens": 1}})

    async def requests(self, request: Request) -> Response:
        last = int(request.query_params.get("last", 50))
        return JSONResponse({"seen": self.seen[-last:], "left": self.left})

    async def chat(self, request: Request) -> Response:
        raw = await request.body()
        entry = {"at": time.time()} | json.loads(raw)
        self.seen.append(entry)
        asked = _last_words(entry["messages"])
        if match := re.search(r"\bfail (\d{3})\b", asked):
            status = int(match[1])
            error = {"message": f"The playground was told to answer {status}.", "code": "playground"}
            return JSONResponse({"error": error}, status, headers={"Retry-After": "7"} if status == 429 else None)
        headers = {"Cache-Control": "no-store"}
        return StreamingResponse(self._stream(entry, asked), media_type="text/event-stream", headers=headers)

    async def _stream(self, body: dict, asked: str):
        done = False
        try:
            if match := re.search(r"\bwait ([\d.]+)\b", asked):
                await asyncio.sleep(float(match[1]))
            written = 0
            async for delta, finish in self._deltas(body, asked):
                body.setdefault("answered", time.time())
                written += 1
                yield _event({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
            usage = USAGE | {"completion_tokens": written, "total_tokens": USAGE["prompt_tokens"] + written}
            yield _event({"choices": [], "usage": usage})
            yield b"data: [DONE]\n\n"
            done = True
        finally:
            if not done:
                self.left.append(time.time())

    async def _deltas(self, body: dict, asked: str):
        model, messages = body["model"], body["messages"]
        called = [message for message in messages if message["role"] == "tool"]
        tool = _tool_for(model, body.get("tools"), asked)
        if tool and messages[-1]["role"] != "tool":
            async for piece in self._slowly("Let me look that up. "):
                yield {"content": piece}, None
            call = {"index": 0, "id": f"call_{len(called)}", "type": "function", "function": tool}
            yield {"tool_calls": [call]}, None
            yield {}, "tool_calls"
            return
        if model == "thinker-1":
            async for piece in self._slowly(THOUGHT):
                yield {"reasoning_content": piece}, None
        async for piece in self._slowly(_answer(model, asked, messages)):
            yield {"content": piece}, None
        yield {}, "stop"

    async def _slowly(self, text: str):
        """Keeps to the clock, so a slow turn does not make the whole reply slower."""
        began = time.perf_counter()
        for index, piece in enumerate(tokens(text)):
            ahead = began + index * self.delay - time.perf_counter()
            if ahead > 0:
                await asyncio.sleep(ahead)
            yield piece


USAGE = {"prompt_tokens": 420, "completion_tokens": 0, "total_tokens": 420}


def _answer(model: str, asked: str, messages: list[dict]) -> str:
    if messages[-1]["role"] == "tool":
        return f"This is what I found:\n\n> {str(messages[-1]['content'])[:200]}\n"
    if "title" in str(messages[0]["content"]).lower() and len(messages) == 2:
        return "Bounded queues"  # Podium asks for the name of a chat
    if match := re.search(r"\bsay (.+)", asked, re.DOTALL):
        return match[1]
    return LONG if model == "writer-1" else SHORT


def _tool_for(model: str, tools: list[dict] | None, asked: str) -> dict | None:
    """`worker-1` uses the first tool. "use some_tool {...}" picks one and says what to send."""
    names = [tool["function"]["name"] for tool in tools or []]
    if match := re.search(r"\buse ([\w-]+)\s*(\{.*\})?", asked, re.DOTALL):
        wanted = next((name for name in names if match[1] in name), None)
        return {"name": wanted, "arguments": match[2] or "{}"} if wanted else None
    return {"name": names[0], "arguments": "{}"} if model == "worker-1" and names else None


def _last_words(messages: list[dict]) -> str:
    """What the person wrote last, without the date and the memories that Podium puts under it."""
    content = next((message["content"] for message in reversed(messages) if message["role"] == "user"), "")
    text = content if isinstance(content, str) else " ".join(block.get("text", "") for block in content)
    return re.sub(r"\s*<context>.*?</context>", "", text, flags=re.DOTALL)


def _embedding(text: str) -> list[float]:
    """Texts with the same words are close to each other."""
    vector = [0.0] * 64
    for word in re.findall(r"\w+", text.lower()):
        vector[hashlib.md5(word.encode()).digest()[0] % 64] += 1.0
    return vector


def _event(data: dict) -> bytes:
    return f"data: {json.dumps(data)}\n\n".encode()


def create_app(delay: float = 0.004) -> Starlette:
    playground = Playground(delay)
    app = Starlette(
        routes=[
            Route("/v1/models", playground.models),
            Route("/v1/chat/completions", playground.chat, methods=["POST"]),
            Route("/v1/embeddings", playground.embeddings, methods=["POST"]),
            Route("/requests", playground.requests),
        ]
    )
    app.state.playground = playground
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8199)
    parser.add_argument("--delay", type=float, default=4, help="milliseconds between two tokens")
    wanted = parser.parse_args()
    uvicorn.run(create_app(wanted.delay / 1000), host="127.0.0.1", port=wanted.port, log_level="warning")


if __name__ == "__main__":
    main()
