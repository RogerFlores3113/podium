"""The places a person gets models from: adding and changing them, and having them ready to be called.

A provider is asked for its models before anything is stored, so a wrong key or address shows at once.
"""

import asyncio
import json
import math
import re
import uuid
from dataclasses import replace
from itertools import chain, count
from typing import Any

import httpx2
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.config import environment_value, settings
from app.db import Database, new_id, now
from app.errors import Problem, invalid, not_found
from app.models import Connection
from app.providers import adapter_for
from app.providers.base import ModelInfo, ProviderError, Target
from app.providers.catalog import complete, known
from app.providers.http import is_local
from app.providers.model_lists import MOST_MODELS, kind_by_name
from app.providers.presets import PRESETS, Preset, preset_for_key
from app.runtime import Runtime
from app.services import user_settings
from app.services.encryption import UnreadableSecret, decrypt, encrypt, hint
from app.services.user_settings import ModelRef

SECRETS = {"key_cipher": "key", "key_env": "key", "headers_cipher": "headers"}  # columns, and what they hold
ACCESS = ("protocol", "base_url", *SECRETS)  # who is asked, and as whom
LONGEST_SECRET = 4_000  # KMS takes 4096 bytes
LONGEST_OPTIONS = 100_000  # room for thousands of ids typed by hand
HEADER_NAME = re.compile(r"[\w!#$%&'*+.^`|~-]+", re.ASCII)
ENDINGS = ("/chat/completions", "/responses", "/messages", "/api/chat", "/api/generate")  # of requests, not of servers
NO_LIST = {"unknown_model", "bad_response", "invalid_request", "overloaded"}  # what a wrong path can look like


async def get_connection(
    session: AsyncSession, user_id: str, connection_id: uuid.UUID, to_change: bool = False
) -> Connection:
    """`to_change` waits for others who are changing it, and lets nobody else until this transaction ends."""
    connection = await session.get(Connection, connection_id, with_for_update=to_change)
    if connection is None or connection.user_id != user_id:
        raise not_found("connection")
    return connection


async def list_connections(session: AsyncSession, user_id: str) -> list[Connection]:
    query = select(Connection).where(Connection.user_id == user_id)
    return list(await session.scalars(query.order_by(Connection.position, Connection.created_at)))


# ---- adding and changing ----


async def create(runtime: Runtime, me: Identity, fields: dict, save_anyway: bool = False) -> Connection:
    """`fields` as in NewConnection. When the provider refuses, a Problem says why and nothing is saved."""
    _refuse_guests(me)
    preset = PRESETS.get(fields.get("preset", "custom"))
    if preset is None:
        raise invalid("Podium does not know this provider. Choose another one.")
    if settings.hosted and preset.local:
        raise _out_of_reach()
    given = {"protocol": preset.protocol, "base_url": "", "key": None, "options": {}} | _given(fields)
    if preset.key == "needed" and not (given["key"] or given.get("key_env") or given.get("headers") or save_anyway):
        raise Problem(422, "bad_key", f"{preset.name} needs a key. Enter it first.")
    columns = await _columns(preset, given)
    connection = Connection(id=new_id(), user_id=me.user_id, preset=preset.id, enabled=True, quirks={}, models=[])
    _set(connection, {"name": _usual_name(preset, columns["base_url"])} | columns)
    if not save_anyway:
        _refuse_foreign_key(connection, given)
    _set_with_models(connection, await _look(runtime, connection, save_anyway))
    async with runtime.db.write() as session:
        last = await session.scalar(select(func.max(Connection.position)).where(Connection.user_id == me.user_id))
        connection.position = 0 if last is None else last + 1
        if "name" not in columns:
            connection.name = await _free_name(session, connection)
        session.add(connection)
        await _use_for_more(session, connection, before=[])
    return connection


async def change(
    runtime: Runtime, me: Identity, connection_id: uuid.UUID, fields: dict, save_anyway: bool = False
) -> Connection:
    """`fields` as in ConnectionChanges, only those that were sent.

    A new address or key is tried out before it replaces the old one.
    """
    _refuse_guests(me)
    connection = await _read(runtime, me, connection_id)
    before = _access(connection)
    given = _given(fields)
    columns = await _columns(_preset_of(connection), given)
    if _origin(columns.get("base_url", connection.base_url)) != _origin(connection.base_url):
        _ask_for_secrets_again(connection, columns)
    changed = {name: value for name, value in columns.items() if value != getattr(connection, name)}
    if changed.keys() & {"base_url", "protocol"}:
        changed |= {"models": [], "models_at": None, "last_error": None, "quirks": {}}  # these are about the old server
    _set(connection, changed)
    if not save_anyway:
        _refuse_foreign_key(connection, given)
    tried = not changed.keys().isdisjoint(ACCESS)
    if tried:
        changed |= await _look(runtime, connection, save_anyway)
    async with runtime.db.write() as session:
        connection = await get_connection(session, me.user_id, connection_id, to_change=True)
        if tried and _access(connection) != before:  # a key tried out at one server must not end up with another
            message = "This connection was changed somewhere else at the same time. Look at it, then try again."
            raise Problem(409, "changed_meanwhile", message)
        models_before = connection.models
        _set_with_models(connection, changed)
        await _use_for_more(session, connection, models_before)
    return connection


async def remove(runtime: Runtime, me: Identity, connection_id: uuid.UUID) -> None:
    _refuse_guests(me)
    async with runtime.db.write() as session:
        await session.delete(await get_connection(session, me.user_id, connection_id))
        await user_settings.forget_connection(session, me.user_id, connection_id)


async def refresh(runtime: Runtime, me: Identity, connection_id: uuid.UUID) -> Connection:
    """The newest list. When there is none to be had, the old one stays and `last_error` says why."""
    _refuse_guests(me)
    connection = await _read(runtime, me, connection_id)
    before = _access(connection)
    found = await _look(runtime, connection, save_anyway=True)
    async with runtime.db.write() as session:
        connection = await get_connection(session, me.user_id, connection_id, to_change=True)
        if _access(connection) == before:  # else this is the list of the old server
            models_before = connection.models
            _set_with_models(connection, found)
            await _use_for_more(session, connection, models_before)
            if not connection.last_error:
                connection.quirks = {}  # what a model refused once may work by now, and is learned again if not
    return connection


async def load(runtime: Runtime, me: Identity, connection_id: uuid.UUID, model_id: str) -> None:
    """Get a model into memory before the first message. Only Ollama can be told to."""
    connection = await _read(runtime, me, connection_id)
    if connection.protocol != "ollama":
        return
    from app.providers import ollama

    try:
        await ollama.load(runtime.http, await asyncio.to_thread(target_for, connection), model_id)
    except ProviderError as error:
        raise as_problem(error) from error


async def _read(runtime: Runtime, me: Identity, connection_id: uuid.UUID) -> Connection:
    """A copy that no session watches. What is tried out on it changes nothing in the database."""
    async with runtime.db.read() as session:
        return await get_connection(session, me.user_id, connection_id)


def _access(connection: Connection) -> list:
    """To compare before and after asking a provider, which takes long enough for another change."""
    return [getattr(connection, name) for name in ACCESS]


def _set(connection: Connection, columns: dict) -> None:
    for name, value in columns.items():
        setattr(connection, name, value)


def _set_with_models(connection: Connection, columns: dict) -> None:
    """What can be chosen follows from several columns, so it is put together after every change."""
    _set(connection, columns)
    connection.models = _offer(connection)


async def _use_for_more(session: AsyncSession, connection: Connection, before: list[dict]) -> None:
    """The first connection that can make pictures, or write down recordings, is chosen for that at once.

    A later one changes nothing. By then the person has the setting, and may have chosen to do without.
    """
    now_used = await user_settings.load(session, connection.user_id)
    query = select(Connection.models).where(Connection.user_id == connection.user_id, Connection.id != connection.id)
    known = [*before, *(model for models in await session.scalars(query) for model in models)]
    chosen = {}
    for use, can in (("image_model", _makes_pictures), ("transcription_model", _writes_down)):
        able = [model["id"] for model in connection.models if can(model)]
        if able and getattr(now_used, use) is None and not any(map(can, known)):
            best = getattr(_preset_of(connection), use)
            model_id = best if best in able else able[0]
            chosen[use] = {"connection_id": str(connection.id), "model_id": model_id}
    if chosen:
        await user_settings.change(session, connection.user_id, chosen)


def _makes_pictures(model: dict) -> bool:
    return model.get("kind") == "image"


def _writes_down(model: dict) -> bool:
    return model.get("kind") == "transcription" or bool(model.get("transcribes"))


def _storable(value: Any) -> Any:
    """JSON can bring zero characters, halves of characters and numbers that are none. Postgres takes no such thing."""
    match value:
        case str():
            return value.replace("\0", "").encode("utf-8", "replace").decode()
        case float() if not math.isfinite(value):
            return None
        case list():
            return [_storable(one) for one in value]
        case dict():
            return {_storable(name): _storable(one) for name, one in value.items()}
    return value


# ---- what a person entered ----


def _given(fields: dict) -> dict:
    """Fields without a value were not meant to change, except for the three that can be taken away."""
    tidy = {name: value.strip() if isinstance(value, str) else value for name, value in _storable(fields).items()}
    return {name: value for name, value in tidy.items() if value is not None or name in ("key", "key_env", "headers")}


async def _columns(preset: Preset, given: dict) -> dict:
    """What is stored for it. Secrets are encrypted here, because hosted that means asking another server."""
    columns = {name: given[name] for name in ("protocol", "enabled", "position") if name in given}
    if given.get("name"):
        columns["name"] = given["name"]
    if "base_url" in given:
        columns["base_url"] = _tidy_address(given["base_url"] or preset.base_url)
    if "options" in given:
        columns["options"] = _tidy_options(given["options"])
    if "headers" in given:
        headers = _tidy_headers(given["headers"] or {})
        columns["headers_cipher"] = await _sealed(json.dumps(headers) if headers else "")
    if given.get("key_env"):
        if settings.hosted:
            raise invalid("Hosted Podium cannot read keys from its environment. Enter the key itself.")
        columns |= {"key_env": given["key_env"], "key_cipher": None, "key_hint": ""}
    elif "key" in given:
        key = given["key"] or ""
        columns |= {"key_env": None, "key_cipher": await _sealed(key), "key_hint": hint(key)}
    elif "key_env" in given:
        columns["key_env"] = None
    return columns


async def _sealed(secret: str) -> bytes | None:
    if len(secret) > LONGEST_SECRET:
        raise invalid("This is too long for a key or for headers.")
    return await asyncio.to_thread(encrypt, secret) if secret else None


def _tidy_address(typed: str) -> str:
    """The address of the server. Documentation often shows the one of a request, and that is what people paste."""
    try:
        url = httpx2.URL(typed).copy_with(query=None, fragment=None)
    except httpx2.InvalidURL:
        url = httpx2.URL()
    address = str(url).rstrip("/")
    if url.scheme not in ("http", "https") or not url.host or (url.port or 0) > 65_535 or len(address) > 1_000:
        raise invalid("Enter the whole address, beginning with https:// or http://.")
    if url.userinfo:
        raise invalid("An address cannot have a password in it. Enter the password as the key.")
    if settings.hosted and (url.scheme != "https" or is_local(address)):
        raise _out_of_reach()
    return next((address.removesuffix(ending) for ending in ENDINGS if address.endswith(ending)), address)


def _tidy_headers(headers: dict[str, str]) -> dict[str, str]:
    """Only what HTTP can carry. A line break inside a value would begin another header."""
    tidy = {name.strip(): value.strip() for name, value in headers.items()}
    for name, value in tidy.items():
        if not HEADER_NAME.fullmatch(name) or not value.isascii() or not value.isprintable():
            raise invalid("A header can only have plain letters, digits and signs, and its name no spaces.")
    return tidy


def _tidy_options(options: dict) -> dict:
    """Each id typed by hand once. What else is in there is for the adapters."""
    typed = options.get("extra_models", [])
    if not isinstance(typed, list) or not all(isinstance(one, str) for one in typed):
        raise invalid("The ids of models have to come as a list of texts.")
    if len(json.dumps(options)) > LONGEST_OPTIONS:
        raise invalid("There is too much in the options of this connection. Take something out.")
    ids = list(dict.fromkeys(one.strip() for one in typed if one.strip()))
    return options | ({"extra_models": ids} if "extra_models" in options else {})


def _usual_name(preset: Preset, address: str) -> str:
    if preset.id != "custom":
        return preset.name
    url = httpx2.URL(address)
    host = f"[{url.host}]" if ":" in url.host else url.host
    return f"{host}:{url.port}"[:100] if url.port else host[:100]


async def _free_name(session: AsyncSession, connection: Connection) -> str:
    """With a number behind it when another one is called the same: two keys for one provider would look alike."""
    rows = await session.scalars(select(Connection.name).where(Connection.user_id == connection.user_id))
    taken = set(rows)
    names = chain([connection.name], (f"{connection.name[:90]} {number}" for number in count(2)))  # 100 fit
    return next(name for name in names if name not in taken)


def _preset_of(connection: Connection) -> Preset:
    return PRESETS.get(connection.preset, PRESETS["custom"])


# ---- what is refused ----


def _refuse_guests(me: Identity) -> None:
    if me.guest:
        raise Problem(403, "guests_cannot", "Guests cannot change models. Sign in to use your own.")


def _out_of_reach() -> Problem:
    here = "Run Podium on your own computer to use the models there."
    return invalid(f"Hosted Podium only reaches https addresses on the internet. {here}")


def _refuse_foreign_key(connection: Connection, given: dict) -> None:
    """A key that is plainly from another company is not even shown to this one."""
    key = environment_value(given["key_env"]) if given.get("key_env") else given.get("key") or ""
    preset, owner = _preset_of(connection), preset_for_key(key)
    if owner and owner is not preset and connection.base_url == preset.base_url:
        raise Problem(422, "bad_key", f"This key belongs to {owner.name}. Enter a key from {preset.name}.")


def _origin(address: str) -> tuple[str, str, int | None]:
    url = httpx2.URL(address)
    return url.scheme, url.host, url.port


def _ask_for_secrets_again(connection: Connection, columns: dict) -> None:
    """What was entered for one server is never sent to another without asking."""
    kept = dict.fromkeys(what for name, what in SECRETS.items() if getattr(connection, name) and name not in columns)
    if kept:
        message = f"This is the address of another server. Enter the {' and the '.join(kept)} for it."
        raise Problem(422, "key_needed", message)


def as_problem(error: ProviderError) -> Problem:
    """What a provider says when nobody is in a chat with it."""
    return Problem(422, error.kind, error.message, error.detail)


# ---- asking for models ----


async def _look(runtime: Runtime, connection: Connection, save_anyway: bool) -> dict:
    """What asking for the models changes: the list and its time, or why there is none."""
    try:
        target = await asyncio.to_thread(target_for, connection)
        address, models = await _find_list(runtime.http, target)
    except (ProviderError, Problem) as error:
        if not save_anyway:
            message = error.message.replace(" in Settings.", ".")  # the form for it is open
            raise Problem(422, error.kind, message, error.detail) from error
        return {"last_error": _storable({"kind": error.kind, "message": error.message, "detail": error.detail})}
    rows = _storable(_in_order(connection, complete(connection.preset, models[:MOST_MODELS])))
    return {"base_url": address, "models": rows, "models_at": now(), "last_error": None}


async def _find_list(http: httpx2.AsyncClient, target: Target) -> tuple[str, list[ModelInfo]]:
    """The models and the address that has them, because many people leave out the /v1 at its end."""
    try:
        return target.base_url, await _list_at(http, target)
    except ProviderError as error:
        if error.kind not in NO_LIST or not _may_lack_version(target):
            raise
        longer = replace(target, base_url=target.base_url + PRESETS.get(target.preset, PRESETS["custom"]).version)
        try:
            return longer.base_url, await _list_at(http, longer)
        except ProviderError as second:
            raise (error if second.kind in NO_LIST else second) from None


def _may_lack_version(target: Target) -> bool:
    typed = target.preset not in PRESETS or target.base_url != PRESETS[target.preset].base_url
    return typed and target.protocol.startswith("openai") and not target.base_url.endswith("/v1")


async def _list_at(http: httpx2.AsyncClient, target: Target) -> list[ModelInfo]:
    try:
        return await adapter_for(target.protocol).models(http, target)
    except ProviderError as error:
        if error.kind != "unknown_model":
            raise
        message = f"There is no list of models at {target.base_url}. Check the address."
        raise ProviderError(error.kind, message, error.detail, status=error.status) from error


# ---- the list as it is kept ----


def _row(model: ModelInfo) -> dict:
    return model.model_dump(mode="json", exclude_defaults=True)


def _in_order(connection: Connection, models: list[ModelInfo]) -> list[dict]:
    """What the provider suggests comes first, then the newest. Without dates the provider's own order stays."""
    first = _preset_of(connection).first_model
    ordered = sorted(models, key=lambda model: (model.id == first, model.released or ""), reverse=True)
    return [_row(model) for model in ordered]


def _offer(connection: Connection) -> list[dict]:
    """What can be chosen: ids typed by hand, then the provider's list, or the catalog where there is no list.

    Models that only the person knows of are marked, so that they can be taken out again.
    """
    listed = [model for model in connection.models if not model.get("typed")]
    models = {model["id"]: model for model in listed or _in_order(connection, known(connection.preset))}
    typed = connection.options.get("extra_models", [])
    for model in complete(connection.preset, [_typed(one) for one in typed if one not in models]):
        models[model.id] = _row(model) | {"typed": True}
    for one in typed:
        if models[one].get("kind") == "other":  # whoever types an id wants to chat with it
            models[one] = models[one] | {"kind": "chat"}
    return [models[one] for one in typed] + [model for one, model in models.items() if one not in typed]


def _typed(model_id: str) -> ModelInfo:
    """Nobody says what it is, but a name with "whisper" in it belongs to no chat model."""
    kind = kind_by_name(model_id)
    return ModelInfo(id=model_id, kind=kind) if kind in ("image", "transcription") else ModelInfo(id=model_id)


def models_of(connection: Connection) -> list[ModelInfo]:
    """What a person can choose from. A connection from before Podium kept lists has none until it is asked."""
    return [ModelInfo(**model) for model in connection.models or _offer(connection)]


def find_model(connection: Connection, model_id: str) -> ModelInfo:
    """What is known about a model. One that is not in the list may still work, so it is not refused."""
    for model in connection.models:
        if model["id"] == model_id:
            return ModelInfo(**model)
    return complete(connection.preset, [ModelInfo(id=model_id)])[0]


# ---- ready to be called ----


def target_for(connection: Connection) -> Target:
    """The connection with its secrets opened. Raises a Problem that says what is missing."""
    key = environment_value(connection.key_env) if connection.key_env else _open(connection, "key_cipher")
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
        headers=json.loads(_open(connection, "headers_cipher") or "{}"),
        options=connection.options,
        quirks=connection.quirks,
    )


async def header_names(connection: Connection) -> list[str]:
    """Of the headers that are sent along. Their values can be secrets, so only the names are shown."""
    if not connection.headers_cipher:
        return []
    try:
        return list(json.loads(await asyncio.to_thread(_open, connection, "headers_cipher")))
    except Problem:
        return []


async def resolve(session: AsyncSession, me: Identity, ref: ModelRef) -> tuple[Target, ModelInfo]:
    """Where to send a request for this model, and what is known about it."""
    connection = await get_connection(session, me.user_id, ref.connection_id)
    if not connection.enabled:
        message = f"{connection.name} is switched off. Switch it on in Settings, or pick another model."
        raise Problem(409, "switched_off", message, connection_id=str(connection.id))
    if me.guest and ref.model_id not in (model["id"] for model in connection.models):
        raise not_found("model")  # the server pays, so it also chooses
    return await asyncio.to_thread(target_for, connection), find_model(connection, ref.model_id)


def lent(user_id: str) -> Connection:
    """What a guest chats with: one model, on the key of the server."""
    preset = PRESETS["openai"]
    about = {"protocol": preset.protocol, "base_url": preset.base_url, "key_env": "OPENAI_API_KEY"}
    connection = Connection(id=new_id(), user_id=user_id, preset=preset.id, name="Podium", enabled=True, **about)
    connection.options, connection.quirks = {}, {}
    connection.models = [_row(model) for model in complete(preset.id, [ModelInfo(id=settings.chat_model)])]
    return connection


async def remember_quirk(db: Database, connection_id: str, model_id: str, quirk: str) -> None:
    """The model refused a field. Not sending it again saves a failed request every time."""
    async with db.write() as session:
        connection = await session.get(Connection, uuid.UUID(connection_id), with_for_update=True)
        if connection is None:
            return
        before = connection.quirks.get(model_id, [])
        if quirk not in before:
            connection.quirks = connection.quirks | {model_id: [*before, quirk]}


def _open(connection: Connection, column: str) -> str:
    cipher = getattr(connection, column)
    try:
        return decrypt(cipher) if cipher else ""
    except UnreadableSecret as error:
        what, again = ("key", "it") if column == "key_cipher" else ("headers", "them")
        message = f"The {what} for {connection.name} can no longer be read. Enter {again} again."
        raise Problem(409, "key_unreadable", message, connection_id=str(connection.id)) from error
