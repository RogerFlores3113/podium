"""Connections to tool servers."""

from app.runtime import Runtime


class Hub:
    def __init__(self, runtime: Runtime):
        self._runtime = runtime

    async def start(self) -> None:
        """Begins to connect to every server that is switched on, without waiting for any."""

    async def close(self) -> None:
        """Ends every connection and every program that was started."""
