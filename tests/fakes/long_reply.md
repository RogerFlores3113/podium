## Short answer

Use **server-sent events** for the reply stream and keep one small `EventSource`-style reader on the client. WebSockets only pay off when the browser has to push data *while* the reply is still arriving, which a chat box rarely does. The three things that matter most for perceived speed are:

1. Flush the first byte as soon as the provider sends it.
2. Never buffer in a proxy between the provider and the browser.
3. Do as little work as possible on the main thread per update.

The rest of this answer walks through a working setup with FastAPI and React, then covers the parts that usually go wrong.

## The server

Here is a minimal endpoint. It forwards provider deltas as they arrive and sends a heartbeat so that idle connections stay open:

```python
from collections.abc import AsyncIterator
import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter()

HEARTBEAT_SECONDS = 15


def encode(event: str, data: dict) -> bytes:
    """Encode one server-sent event."""
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    return f"event: {event}\ndata: {payload}\n\n".encode()


async def relay(request: Request, source: AsyncIterator[str]) -> AsyncIterator[bytes]:
    queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=256)

    async def pump() -> None:
        try:
            async for delta in source:
                await queue.put(delta)
        finally:
            await queue.put(None)

    task = asyncio.create_task(pump())
    try:
        while not await request.is_disconnected():
            try:
                delta = await asyncio.wait_for(queue.get(), HEARTBEAT_SECONDS)
            except TimeoutError:
                yield b": keep-alive\n\n"
                continue
            if delta is None:
                yield encode("done", {})
                return
            yield encode("delta", {"text": delta})
    finally:
        task.cancel()


@router.post("/api/chat")
async def chat(request: Request) -> StreamingResponse:
    body = await request.json()
    source = request.app.state.provider.stream(body["messages"])
    headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
    return StreamingResponse(relay(request, source), media_type="text/event-stream", headers=headers)
```

A few notes on why it looks like this:

- `asyncio.Queue` separates the provider's pace from the browser's pace. If the browser stalls, the queue fills and back-pressure reaches the provider.
- The heartbeat is a comment line (it starts with `:`), so the client parser ignores it.
- `X-Accel-Buffering: no` tells nginx to pass bytes straight through. See the [nginx docs](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_buffering) for the matching directive.

## The client

`EventSource` cannot send a request body, so use `fetch` and read the stream yourself:

```ts
type StreamEvent =
  | { type: "delta"; text: string }
  | { type: "done" }
  | { type: "error"; message: string };

export async function* readEvents(response: Response): AsyncGenerator<StreamEvent> {
  if (!response.body) throw new Error("The server sent no body.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    let end: number;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const frame = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const event = parseFrame(frame);
      if (event) yield event;
    }
  }
}

function parseFrame(frame: string): StreamEvent | null {
  let type = "message";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith(":")) continue;
    if (line.startsWith("event:")) type = line.slice(6).trim();
    if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  if (type === "message" && data.length === 0) return null;
  return { type, ...JSON.parse(data.join("\n") || "{}") } as StreamEvent;
}
```

## How the options compare

| Transport | Client can send mid-stream | Works through most proxies | Reconnect built in | Good fit |
| :-- | :-: | :-: | :-: | :-- |
| Server-sent events | No | Yes | Yes, with `EventSource` | Chat replies, progress updates |
| `fetch` streaming | No | Yes | No, write your own | Chat replies that need a request body |
| WebSocket | Yes | Sometimes | No | Voice, shared editing, live cursors |
| Long polling | No | Yes | Not needed | Very old networks |

> **Note:** HTTP/1.1 browsers allow six connections per host. If a user opens several tabs that each hold a stream, new requests queue behind them. HTTP/2 lifts that limit, but only over TLS.

## Things that usually go wrong

- **Buffered output.** Compression middleware collects bytes until it has a full block. Turn it off for the stream route.
- **Lost characters.** Decoding each chunk on its own breaks characters that span two chunks. `TextDecoderStream` handles that, and a plain `TextDecoder` needs `{ stream: true }`.
- **Slow rendering.** Parsing the full message for every token costs more as the reply grows:
  - At 200 tokens nobody notices.
  - At 2,000 tokens the page starts to drop frames.
  - At 8,000 tokens typing in the message box feels heavy.
- **Forgotten cancellation.** Pass an `AbortSignal` to `fetch` and cancel the provider call when the client goes away.

To check that nothing buffers, run this and watch the timing of each line:

```bash
curl -N -s -X POST http://127.0.0.1:8000/api/chat \
  -H 'content-type: application/json' \
  -d '{"messages":[{"role":"user","content":"Count to ten"}]}' \
  | while IFS= read -r line; do printf '%s %s\n' "$(date +%S.%3N)" "$line"; done
```

If every line carries the same timestamp, something in between is holding the bytes back. Start from the browser and work inwards: dev tools, then the proxy, then the application server.

## What I would do

Start with `fetch` streaming over HTTP/1.1 on `127.0.0.1`, because a local app has one user and rarely more than two or three open streams. Move to HTTP/2 only if you add a hosted mode. Keep the event names short, version the payload with a `v` field from day one, and write one test that asserts the first delta reaches the client in under *100 ms* with a fake provider.

## Putting the client together

The reader above yields events, so the component that owns the reply only has to collect them. Keep the network code out of React, and hand React plain text:

```ts
export async function streamReply(
  messages: ChatMessage[],
  onText: (text: string) => void,
  signal: AbortSignal,
): Promise<"done" | "stopped"> {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ messages }),
    signal,
  });
  if (!response.ok) throw await toProblem(response);
  try {
    for await (const event of readEvents(response)) {
      if (event.type === "delta") onText(event.text);
      if (event.type === "error") throw new Error(event.message);
      if (event.type === "done") return "done";
    }
  } catch (error) {
    if (signal.aborted) return "stopped";
    throw error;
  }
  return "stopped";
}
```

There are three details in there that are easy to miss:

1. A `fetch` that is aborted *rejects*, so check `signal.aborted` before you treat it as a failure.
2. A stream that ends without a `done` event was cut off. Return a different value so the page can say so.
3. `toProblem` should read the body once and turn it into something a person can act on, for example "Your OpenAI key was rejected" with a link to [Settings](https://example.com/settings/providers).

### Timings to aim for

| Step | Local model | Hosted model |
| :-- | --: | --: |
| Request leaves the browser | 2 ms | 2 ms |
| Server starts the provider call | 5 ms | 5 ms |
| First token arrives | 80 to 400 ms | 300 to 1,200 ms |
| First word on screen | 10 ms later | 10 ms later |
