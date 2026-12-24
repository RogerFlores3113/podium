"""Sends what happens in a run to every browser that watches."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable

FRAME_SECONDS = 1 / 60  # screens cannot show text more often than this


class Feed:
    """The first piece of text leaves at once. After that, text waits for the next screen frame."""

    def __init__(self, snapshot: Callable[[], dict]):
        self._snapshot = snapshot
        self._watchers: set[asyncio.Queue[str | None]] = set()
        self._waiting: dict[tuple[uuid.UUID, int], list[str]] = {}
        self._timer: asyncio.TimerHandle | None = None
        self._flushed_at = 0.0
        self.closed = False

    def text(self, message_id: uuid.UUID, index: int, text: str) -> None:
        self._waiting.setdefault((message_id, index), []).append(text)
        if self._timer is not None:
            return
        loop = asyncio.get_running_loop()
        wait = self._flushed_at + FRAME_SECONDS - loop.time()
        if wait <= 0:
            self._flush()
        else:
            self._timer = loop.call_later(wait, self._flush)

    def send(self, frame: dict) -> None:
        """Anything but text. Text that came before it goes first."""
        self._flush()
        self._deliver(frame)

    def close(self) -> None:
        self.send({"type": "end"})
        self.closed = True
        for watcher in self._watchers:
            watcher.put_nowait(None)

    async def watch(self) -> AsyncIterator[str]:
        """Server-sent events: everything so far as one snapshot, then what follows."""
        self._flush()
        watcher: asyncio.Queue[str | None] = asyncio.Queue()
        watcher.put_nowait(_event(self._snapshot()))
        if self.closed:
            watcher.put_nowait(_event({"type": "end"}))
            watcher.put_nowait(None)
        self._watchers.add(watcher)
        try:
            while (event := await watcher.get()) is not None:
                yield event
        finally:
            self._watchers.discard(watcher)

    def _flush(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        waiting, self._waiting = self._waiting, {}
        for (message_id, index), pieces in waiting.items():
            self._deliver({"type": "text", "id": str(message_id), "index": index, "text": "".join(pieces)})
        self._flushed_at = asyncio.get_running_loop().time()

    def _deliver(self, frame: dict) -> None:
        if self._watchers:
            event = _event(frame)
            for watcher in self._watchers:
                watcher.put_nowait(event)


def _event(frame: dict) -> str:
    return f"data: {json.dumps(frame, ensure_ascii=False, separators=(',', ':'), default=str)}\n\n"
