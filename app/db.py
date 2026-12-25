"""The database: a file in the data folder, or Postgres when hosted. Same code for both."""

import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime

import aiosqlite
from sqlalchemy import JSON, BigInteger, DateTime, Integer, MetaData, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

Json = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
# SQLite only gives a table a stable row number when the column type is exactly INTEGER.
RowNumber = BigInteger().with_variant(Integer, "sqlite")

SQLITE_PRAGMAS = {
    "journal_mode": "WAL",  # readers and the writer never block each other
    "synchronous": "NORMAL",  # a power cut can lose the last moments, never damage the file
    "busy_timeout": 5000,
    "foreign_keys": "ON",
    "secure_delete": "ON",  # what is deleted is overwritten, not only forgotten
    "cache_size": -32000,
    "temp_store": "MEMORY",
    "journal_size_limit": 64 * 1024 * 1024,
}


def now() -> datetime:
    return datetime.now(UTC)


def new_id() -> uuid.UUID:
    return uuid.uuid4()


class UtcDateTime(TypeDecorator):
    """Stored without a time zone, as the old tables did. Always UTC, and always aware in Python."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return value.astimezone(UTC).replace(tzinfo=None) if value else None

    def process_result_value(self, value, dialect):
        return value.replace(tzinfo=UTC) if value else None


class Base(DeclarativeBase):
    # The names Postgres gives on its own, so migrated and freshly made databases agree.
    metadata = MetaData(
        naming_convention={
            "pk": "%(table_name)s_pkey",
            "fk": "%(table_name)s_%(column_0_name)s_fkey",
            "uq": "%(table_name)s_%(column_0_name)s_key",
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "ck": "%(table_name)s_%(constraint_name)s_check",
        }
    )
    type_annotation_map = {datetime: UtcDateTime, dict: Json, list: Json}


class Database:
    """Sessions for reading and for writing.

    SQLite allows one writer at a time. All writes share one connection, so they queue inside
    Podium instead of failing with "database is locked". Keep a write short: never wait for a
    model, a tool or the network inside `write()`.
    """

    def __init__(self, url: str):
        self.url = url
        self.is_sqlite = make_url(url).get_backend_name() == "sqlite"
        if self.is_sqlite:
            self.reader = _sqlite_engine(url, begin="BEGIN DEFERRED", pool_size=4, read_only=True)
            self.writer = _sqlite_engine(url, begin="BEGIN IMMEDIATE", pool_size=1, read_only=False)
        else:
            self.reader = self.writer = _engine(url, pool_pre_ping=True)
        self._read = async_sessionmaker(self.reader, expire_on_commit=False)
        self._write = async_sessionmaker(self.writer, expire_on_commit=False)

    @asynccontextmanager
    async def read(self) -> AsyncIterator[AsyncSession]:
        async with self._read() as session:
            yield session

    @asynccontextmanager
    async def write(self) -> AsyncIterator[AsyncSession]:
        """One transaction: committed at the end of the block, undone if the block raises."""
        async with self._write.begin() as session:
            yield session

    async def close(self) -> None:
        await self.reader.dispose()
        if self.writer is not self.reader:
            await self.writer.dispose()


class _Cursor:
    """Runs a statement and reads its rows in one trip to the thread of its connection.

    The cursor of aiosqlite makes four: to open, run, read and close. Each trip waits until two threads have changed
    places, and that takes longer than most of our statements. A transaction begins with the trip of its first one.
    """

    def __init__(self, connection: aiosqlite.Connection):
        self._connection = connection
        self._rows: list = []
        self.description, self.rowcount, self.lastrowid, self.arraysize = None, -1, None, 1

    async def __aenter__(self) -> "_Cursor":
        return self

    async def execute(self, statement: str, parameters=()) -> None:
        await self._trip(sqlite3.Connection.execute, statement, parameters)

    async def executemany(self, statement: str, parameters) -> None:
        await self._trip(sqlite3.Connection.executemany, statement, parameters)

    async def fetchall(self) -> list:
        return self._rows

    async def close(self) -> None:
        """It was closed at the end of the trip, also when nobody waited for that."""

    async def _trip(self, run: Callable, statement: str, parameters) -> None:
        begin, self._connection.to_begin = self._connection.to_begin, None

        def there():
            if begin:
                self._connection._conn.execute(begin)
            with closing(run(self._connection._conn, statement, parameters)) as cursor:
                rows = cursor.fetchall() if cursor.description else []
                return rows, cursor.description, cursor.rowcount, cursor.lastrowid  # the count is right after the rows

        self._rows, self.description, self.rowcount, self.lastrowid = await self._connection._execute(there)


def _engine(url: str, **options) -> AsyncEngine:
    """Its errors do not quote the values of a statement. They go to the log, and the values are chats and files."""
    return create_async_engine(url, hide_parameters=True, **options)


def _sqlite_engine(url: str, *, begin: str, pool_size: int, read_only: bool) -> AsyncEngine:
    engine = _engine(url, pool_size=pool_size, max_overflow=0, pool_timeout=60)

    @event.listens_for(engine.sync_engine, "connect")
    def configure(connection, _record):
        driver = connection.driver_connection
        driver.cursor, driver.to_begin = lambda: _Cursor(driver), None
        connection.isolation_level = None  # the "begin" hook below chooses the lock, not the driver
        cursor = connection.cursor()
        for name, value in SQLITE_PRAGMAS.items():
            cursor.execute(f"PRAGMA {name} = {value}")
        if read_only:
            cursor.execute("PRAGMA query_only = ON")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def start_transaction(connection):
        connection.connection.driver_connection.to_begin = begin

    return engine
