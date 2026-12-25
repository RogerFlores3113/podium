"""A scripted model server and a client for it. See wire.py."""

import ssl

import httpx2
import pytest

from tests.providers.wire import ModelServer

NO_TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # loading the certificates for every test would take longest


@pytest.fixture
async def server():
    async with ModelServer() as server:
        yield server


@pytest.fixture
async def http():
    """Like the client of a running Podium, but it gives up after five seconds of silence."""
    async with httpx2.AsyncClient(timeout=5, verify=NO_TLS, trust_env=False) as client:
        yield client


@pytest.fixture(params=["whole", "bytes", "events"])
def every_way(request, server):
    """The network may cut a stream anywhere, or deliver it slowly."""
    server.delivery = request.param


@pytest.fixture
def no_waiting(monkeypatch) -> list[float]:
    """Tries again at once. The list says how long each wait would have been."""
    waits = []

    async def note(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.providers.http.sleep", note)
    return waits
