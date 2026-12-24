"""The places a person gets models from, ready to be called."""

import json
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.config import environment_value
from app.db import Database
from app.errors import Problem, not_found
from app.models import Connection
from app.providers.base import ModelInfo, Target
from app.services.encryption import UnreadableSecret, decrypt
from app.services.user_settings import ModelRef


async def get_connection(session: AsyncSession, user_id: str, connection_id: uuid.UUID) -> Connection:
    connection = await session.get(Connection, connection_id)
    if connection is None or connection.user_id != user_id:
        raise not_found("connection")
    return connection


async def list_connections(session: AsyncSession, user_id: str) -> list[Connection]:
    query = select(Connection).where(Connection.user_id == user_id)
    return list(await session.scalars(query.order_by(Connection.position, Connection.created_at)))


def target_for(connection: Connection) -> Target:
    """The connection with its secrets opened. Raises a Problem that says what is missing."""
    try:
        key = environment_value(connection.key_env) if connection.key_env else _open(connection.key_cipher)
        headers = json.loads(_open(connection.headers_cipher) or "{}")
    except UnreadableSecret as error:
        message = f"The key for {connection.name} can no longer be read. Enter it again."
        raise Problem(409, "key_unreadable", message, connection_id=str(connection.id)) from error
    if connection.key_env and not key:
        message = f"{connection.key_env} is not set where Podium was started."
        raise Problem(409, "key_missing", message, connection_id=str(connection.id))
    return Target(
        id=str(connection.id),
        name=connection.name,
        preset=connection.preset,
        protocol=connection.protocol,
        base_url=connection.base_url,
        key=key,
        headers=headers,
        options=connection.options,
        quirks=connection.quirks,
    )


async def resolve(session: AsyncSession, me: Identity, ref: ModelRef) -> tuple[Target, ModelInfo]:
    """Where to send a request for this model, and what is known about it."""
    connection = await get_connection(session, me.user_id, ref.connection_id)
    return target_for(connection), find_model(connection, ref.model_id)


async def remember_quirk(db: Database, connection_id: str, model_id: str, quirk: str) -> None:
    """The model refused a field. Not sending it again saves a failed request every time."""
    async with db.write() as session:
        connection = await session.get(Connection, uuid.UUID(connection_id))
        if connection is None:
            return
        known = connection.quirks.get(model_id, [])
        if quirk not in known:
            connection.quirks = connection.quirks | {model_id: [*known, quirk]}


def _open(cipher: bytes | None) -> str:
    return decrypt(cipher) if cipher else ""


def find_model(connection: Connection, model_id: str) -> ModelInfo:
    """What is known about a model. One that is not in the list may still work, so it is not refused."""
    for model in connection.models:
        if model["id"] == model_id:
            return ModelInfo(**model)
    return ModelInfo(id=model_id, name=model_id)
