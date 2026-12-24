"""Work that happens next to requests, inside this process.

Nothing is queued anywhere else. Each job finds its work in the database, so what a restart
interrupts is found again by the next round.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine

logger = logging.getLogger(__name__)


class Jobs:
    def __init__(self) -> None:
        self._tasks: set[asyncio.Task] = set()

    def soon(self, work: Coroutine) -> None:
        """Run once, without making anyone wait for it. A failure is logged."""
        task = self._keep(self._once(work))
        task.add_done_callback(lambda _task: work.close())  # it may have been cancelled before its first step

    def every(self, seconds: float, work: Callable[[], Awaitable[None]]) -> None:
        """Run now and then again after each pause. A failure does not stop later rounds."""
        self._keep(self._forever(seconds, work))

    async def close(self) -> None:
        while self._tasks:  # a job that ends can begin another one
            ending = list(self._tasks)
            self._tasks.clear()
            for task in ending:
                task.cancel()
            await asyncio.gather(*ending, return_exceptions=True)

    def _keep(self, work: Coroutine) -> asyncio.Task:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _once(self, work: Awaitable) -> None:
        try:
            await work
        except Exception:
            logger.exception("Background work failed")

    async def _forever(self, seconds: float, work: Callable[[], Awaitable[None]]) -> None:
        while True:
            await self._once(work())
            await asyncio.sleep(seconds)
