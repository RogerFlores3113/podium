"""Runs migrations on the connection Podium passes in, or on Podium's own database from the command line."""

import asyncio

from alembic import context

from app import models, paths, search  # noqa: F401  (search adds the full-text indexes to the tables)
from app.config import settings
from app.db import Base, Database


def run(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


async def run_from_command_line() -> None:
    db = Database(settings.resolve_database_url(paths.data_dir()))
    async with db.writer.begin() as connection:
        await connection.run_sync(run)
    await db.close()


if connection := context.config.attributes.get("connection"):
    run(connection)
else:
    asyncio.run(run_from_command_line())
