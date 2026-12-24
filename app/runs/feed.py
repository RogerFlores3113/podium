"""Sends what happens in a run to every browser that watches."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable

FRAME_SECONDS = 1 / 60  # screens cannot show text more often than this
QUIET_SECONDS = 15  # proxies cut a connection that says nothing for too long, and models can think for minutes
MOST_WAITING = 4_000_000  # characters kept for one browser that does not read them
STILL_HERE = ": still here\n\n"  # a comment, which readers of server-sent events skip


class Feed:
    """The first piece of text leaves at once. After that, text waits for the next screen frame."""

    def __init__(self, snapshot: Callable[[], dict]):
        self._snapshot = snapshot
        self._watchers: set[_Watcher] = set()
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
            watcher.end()

    async def watch(self) -> AsyncIterator[str]:
        """Server-sent events: everything so far as one snapshot, then what follows.

        For a browser that is too slow, or gone without a word, this stops without the end frame. When it
        connects again, one snapshot has all that it missed.
        """
        self._flush()
        watcher = _Watcher()
        watcher.put(_event(self._snapshot()))
        if self.closed:
            watcher.put(_event({"type": "end"}))
            watcher.end()
        self._watchers.add(watcher)
        try:
            while (event := await watcher.next()) is not None:
                yield event
        finally:
            self._watchers.discard(watcher)

    def _flush(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if not self._waiting:
            return
        waiting, self._waiting = self._waiting, {}
        for (message_id, index), pieces in waiting.items():
            self._deliver({"type": "text", "id": str(message_id), "index": index, "text": "".join(pieces)})
        self._flushed_at = asyncio.get_running_loop().time()

    def _deliver(self, frame: dict) -> None:
        if self._watchers:
            event = _event(frame)
            for watcher in list(self._watchers):
                watcher.put(event)
                if watcher.size > MOST_WAITING:
                    watcher.give_up()
                    self._watchers.discard(watcher)


class _Watcher:
    """What one browser still has to get."""

    def __init__(self) -> None:
        self.size = 0  # characters
        self._events: asyncio.Queue[str | None] = asyncio.Queue()

    def put(self, event: str) -> None:
        self.size += len(event)
        self._events.put_nowait(event)

    def end(self) -> None:
        self._events.put_nowait(None)

    def give_up(self) -> None:
        self._events = asyncio.Queue()
        self.end()

    async def next(self) -> str | None:
        try:
            async with asyncio.timeout(QUIET_SECONDS):
                event = await self._events.get()
        except TimeoutError:
            return STILL_HERE
        self.size -= len(event or "")
        return event


def _event(frame: dict) -> str:
    return f"data: {json.dumps(frame, ensure_ascii=False, separators=(',', ':'), default=str)}\n\n"
