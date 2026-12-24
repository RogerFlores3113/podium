"""The database: a file in the data folder, or Postgres when hosted. Same code for both."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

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


def _engine(url: str, **options) -> AsyncEngine:
    """Its errors do not quote the values of a statement. They go to the log, and the values are chats and files."""
    return create_async_engine(url, hide_parameters=True, **options)


def _sqlite_engine(url: str, *, begin: str, pool_size: int, read_only: bool) -> AsyncEngine:
    engine = _engine(url, pool_size=pool_size, max_overflow=0, pool_timeout=60)

    @event.listens_for(engine.sync_engine, "connect")
    def configure(connection, _record):
        connection.isolation_level = None  # the "begin" hook below chooses the lock, not the driver
        cursor = connection.cursor()
        for name, value in SQLITE_PRAGMAS.items():
            cursor.execute(f"PRAGMA {name} = {value}")
        if read_only:
            cursor.execute("PRAGMA query_only = ON")
        cursor.close()

    @event.listens_for(engine.sync_engine, "begin")
    def start_transaction(connection):
        connection.exec_driver_sql(begin)

    return engine
