"""Every test gets its own empty data folder and none of the developer's keys or settings."""

import os
import uuid
from contextlib import asynccontextmanager

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app import appkey, config
from app.auth import new_session
from app.db import Database
from app.main import create_app
from app.runtime import Runtime
from app.schema import prepare

# For example postgresql+asyncpg://assistant:assistant_dev@127.0.0.1:5432/postgres
POSTGRES = os.environ.get("PODIUM_TEST_POSTGRES", "")
needs_postgres = pytest.mark.skipif(not POSTGRES, reason="set PODIUM_TEST_POSTGRES to run this against Postgres")

DEFAULTS = config.Settings(_env_file=None, _env_prefix="NOT_READ_IN_TESTS_")


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    for name, value in DEFAULTS:
        monkeypatch.setattr(config.settings, name, value)
    monkeypatch.setattr(config.settings, "podium_data_dir", tmp_path / "podium")
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / "no.env")
    for name in list(os.environ):
        if name.endswith(("_API_KEY", "_TOKEN")):
            monkeypatch.delenv(name)
    appkey.forget_cached_key()
    yield tmp_path / "podium"
    appkey.forget_cached_key()


@asynccontextmanager
async def empty_postgres():
    """The address of a new Postgres database that is gone afterwards."""
    name = f"podium_test_{uuid.uuid4().hex}"
    server = create_async_engine(POSTGRES, isolation_level="AUTOCOMMIT")
    async with server.connect() as connection:
        await connection.execute(text(f"CREATE DATABASE {name}"))
    try:
        yield POSTGRES.rsplit("/", 1)[0] + f"/{name}"
    finally:
        async with server.connect() as connection:
            await connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
        await server.dispose()


@pytest.fixture
async def postgres_url():
    async with empty_postgres() as url:
        yield url


@asynccontextmanager
async def empty_sqlite(folder):
    yield f"sqlite+aiosqlite:///{folder / 'test.db'}"


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=needs_postgres)])
async def db(request, tmp_path):
    """A prepared database. Tests that use it run on SQLite, and on Postgres where one is available."""
    async with empty_sqlite(tmp_path) if request.param == "sqlite" else empty_postgres() as url:
        database = Database(url)
        await prepare(database)
        yield database
        await database.close()


@pytest.fixture
async def runtime(db, monkeypatch):
    """Everything a running Podium has, on a prepared database, without a web server."""
    monkeypatch.setattr(config.settings, "podium_database_url", db.url)
    async with Runtime(port=7635).running() as runtime:
        yield runtime


@pytest.fixture
async def visitor(runtime):
    """A browser that has not signed in."""
    app = create_app(runtime.port)
    app.state.runtime = runtime
    transport = httpx2.ASGITransport(app)
    async with httpx2.AsyncClient(transport=transport, base_url="http://127.0.0.1:7635") as client:
        yield client


@pytest.fixture
async def client(visitor):
    """A browser that has signed in."""
    visitor.headers["Authorization"] = f"Bearer {new_session()}"
    return visitor
