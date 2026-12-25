"""What lives as long as the process. Every request and every run gets it handed in."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2

from app import paths
from app.addresses import public_client
from app.auth import Identity, SignInDesk, ensure_user
from app.config import settings
from app.db import Database
from app.jobs import Jobs
from app.models import LOCAL_USER
from app.pace import Pace
from app.schema import prepare
from app.services.storage import make_storage

HEADERS = {"User-Agent": "Podium"}


class Runtime:
    def __init__(self, port: int):
        # The first two need this class to describe what they are given. The last is only for hosted Podium.
        from app.mcp.hub import Hub
        from app.runs.manager import RunManager
        from app.services.guests import Door

        self.port = port
        self.data_dir = paths.data_dir()
        self.db = Database(settings.resolve_database_url(self.data_dir))
        self.storage = make_storage(self.data_dir)
        self.http = model_client()
        self.web = web_client()
        self.jobs = Jobs()
        self.desk = SignInDesk()
        self.door = Door()
        self.asked = Pace(most=60, seconds=3600)  # questions of other apps to the person's models
        self.runs = RunManager(self)
        self.mcp = Hub(self)

    @asynccontextmanager
    async def running(self) -> AsyncIterator["Runtime"]:
        await prepare(self.db)
        if not settings.hosted:
            await ensure_user(self.db, Identity(LOCAL_USER))
        await self.runs.sweep()
        await self.mcp.start()
        try:
            yield self
        finally:
            await self.runs.close()
            await self.mcp.close()
            await self.jobs.close()
            await self.http.aclose()
            await self.web.aclose()
            await self.db.close()


def model_client() -> httpx2.AsyncClient:
    """One pool for all model traffic, so a reply never waits for a new TLS handshake.

    A model can think for minutes before its next byte, hence the long read limit.
    """
    limits = httpx2.Limits(max_connections=200, max_keepalive_connections=50, keepalive_expiry=120)
    timeout = httpx2.Timeout(connect=10, read=600, write=60, pool=10)
    if settings.hosted:  # people enter addresses here, and the server stands next to its database
        return public_client(limits=limits, timeout=timeout, headers=HEADERS)
    direct = httpx2.AsyncHTTPTransport(limits=limits)  # a proxy is for the internet, not for local models
    mounts = {f"all://{host}": direct for host in ("127.0.0.1", "localhost", "[::1]", "host.docker.internal")}
    return httpx2.AsyncClient(limits=limits, timeout=timeout, headers=HEADERS, mounts=mounts)


def web_client() -> httpx2.AsyncClient:
    """For pages and search engines."""
    return public_client(timeout=20, headers=HEADERS, follow_redirects=True)
