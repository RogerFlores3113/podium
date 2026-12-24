"""Makes a new database, or brings an older one up to date."""

import asyncio
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection

from app import models, search  # noqa: F401  (both add to Base.metadata)
from app.db import Base, Database, now
from app.paths import private_dir, private_file

# The newest file in migrations/versions. A test compares the two, so starting up need not load Alembic.
NEWEST = "c4d8e2f6a1b3"
KNOWN = {
    "b4590ddcd010",
    "8210bae2b443",
    "ca316cd7fec5",
    "dc368990e622",
    "a1b2c3d4e5f6",
    "e7f3a1b9c042",
    NEWEST,
}


class NewerDatabase(RuntimeError):
    """The data was last used by a newer Podium. Running anyway could damage it."""


class OtherDatabase(RuntimeError):
    """The database belongs to another app."""


async def prepare(db: Database) -> None:
    """Safe to run on every start, also by several processes at once."""
    if db.is_sqlite:
        private_file(Path(make_url(db.url).database))
    async with _alone(db) as connection:
        version = await connection.run_sync(_version)
        if version is None:
            await connection.run_sync(_create)
        elif version not in KNOWN:
            message = f"This data was last used by a newer Podium (schema {version}). Update Podium to open it."
            raise NewerDatabase(message)
        elif version != NEWEST:
            if db.is_sqlite:  # nothing has changed yet and nobody else can write, so this is the state to go back to
                await asyncio.to_thread(back_up, Path(make_url(db.url).database), version)
            await connection.run_sync(_upgrade)
            if db.is_sqlite and (lost := (await connection.exec_driver_sql("PRAGMA foreign_key_check")).fetchall()):
                raise RuntimeError(f"The upgrade left rows that point nowhere: {lost[:3]}")


@asynccontextmanager
async def _alone(db: Database) -> AsyncIterator[AsyncConnection]:
    """One transaction that no other start can overlap: all of an upgrade happens, or nothing of it."""
    if not db.is_sqlite:
        async with db.writer.begin() as connection:
            await connection.execute(text("SELECT pg_advisory_xact_lock(7635)"))
            yield connection
        return
    # An upgrade that rebuilds a table drops the old one, and with foreign keys on SQLite then deletes
    # every row that points to it. The setting is ignored inside a transaction, so it changes before.
    async with db.writer.connect() as connection:
        driver = (await connection.get_raw_connection()).driver_connection
        await driver.execute("PRAGMA foreign_keys = OFF")
        try:
            async with connection.begin():
                yield connection
        finally:
            await driver.execute("PRAGMA foreign_keys = ON")


def _version(connection) -> str | None:
    """The schema version, or None for an empty database."""
    tables = set(inspect(connection).get_table_names())
    if "alembic_version" in tables:
        return connection.scalar(text("SELECT version_num FROM alembic_version"))
    if shared := sorted(tables & set(Base.metadata.tables)):
        raise OtherDatabase(f"This database already has tables from another app ({', '.join(shared)}).")
    return None


def _create(connection) -> None:
    Base.metadata.create_all(connection)
    connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)"))
    connection.execute(text("INSERT INTO alembic_version VALUES (:version)"), {"version": NEWEST})


def _upgrade(connection) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["connection"] = connection
    command.upgrade(config, "head")


def back_up(database: Path, label: str) -> Path:
    """Copy a SQLite database that may be in use. Returns the copy, kept in `backups` beside it."""
    folder = private_dir(database.parent / "backups")
    copy = private_file(folder / f"{database.stem}-{label}-{now():%Y%m%d-%H%M%S}.db")
    source, target = sqlite3.connect(database), sqlite3.connect(copy)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    return copy
