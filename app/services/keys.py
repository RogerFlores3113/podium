"""Keys for tools: search engines and the Python sandbox. Encrypted here, or taken from the environment."""

import asyncio
from dataclasses import dataclass
from typing import Literal

import httpx2
from sqlalchemy import bindparam, delete, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.config import environment_value, settings
from app.errors import Problem, invalid, not_found
from app.models import Secret
from app.runtime import Runtime
from app.services.encryption import UnreadableSecret, decrypt, encrypt, hint

LONGEST = 4_000  # characters of a key. KMS takes 4096 bytes


@dataclass(frozen=True, slots=True)
class Service:
    title: str
    variable: str = ""  # counts as well, where it is set
    lent: bool = False  # hosted Podium lets everybody use its own
    is_address: bool = False  # it needs to know where a server is, not a key
    page: str | None = None  # where a person gets a key


SERVICES = {
    "tavily": Service("Tavily", "TAVILY_API_KEY", lent=True, page="https://app.tavily.com/home"),
    "brave": Service("Brave", "BRAVE_API_KEY", page="https://api-dashboard.search.brave.com/app/keys"),
    "exa": Service("Exa", "EXA_API_KEY", page="https://dashboard.exa.ai/api-keys"),
    "searxng": Service("SearXNG", is_address=True),
    "e2b": Service("E2B", "E2B_API_KEY", lent=True),
}


@dataclass(frozen=True, slots=True)
class Key:
    """What may be told about a key. Never the key."""

    name: str
    source: Literal["saved", "environment"]
    hint: str


SAVED = select(Secret.name, Secret.hint).where(Secret.user_id == bindparam("user"))


async def available(session: AsyncSession, me: Identity) -> dict[str, Key]:
    """The keys this person can use, by name."""
    lent = {name: _from_environment(service) for name, service in SERVICES.items()}
    keys = {
        name: Key(name, "environment", "" if settings.hosted else hint(value)) for name, value in lent.items() if value
    }
    own = await session.execute(SAVED, {"user": me.user_id})
    return keys | {name: Key(name, "saved", shown) for name, shown in own if name in SERVICES}


async def value_of(runtime: Runtime, me: Identity, name: str) -> str:
    """The person's own key, else the one from the environment. Empty when there is none."""
    async with runtime.db.read() as session:
        cipher = await session.scalar(select(Secret.cipher).where(*_mine(me, name)))
    if cipher is None:
        return _from_environment(SERVICES[name])
    try:
        return await asyncio.to_thread(decrypt, cipher)
    except UnreadableSecret as error:
        message = f"The key for {SERVICES[name].title} can no longer be read. Enter it again."
        raise Problem(409, "key_unreadable", message) from error


async def store(runtime: Runtime, me: Identity, name: str, typed: str) -> Key:
    """Keep a key, or the address of a server, in place of the one before."""
    service = _known(name)
    if settings.hosted and me.guest:
        raise Problem(403, "guests_cannot", "Guests cannot add keys. Sign in to use your own.")
    value = _checked(service, typed.strip())
    shown = value[-10:] if service.is_address else hint(value)
    cipher = await asyncio.to_thread(encrypt, value)
    insert = sqlite.insert if runtime.db.is_sqlite else postgresql.insert
    async with runtime.db.write() as session:
        row = insert(Secret).values(user_id=me.user_id, name=name, cipher=cipher, hint=shown)
        await session.execute(
            row.on_conflict_do_update(index_elements=["user_id", "name"], set_={"cipher": cipher, "hint": shown})
        )
    return Key(name, "saved", shown)


async def forget(runtime: Runtime, me: Identity, name: str) -> None:
    """Delete the person's own key. One from the environment stays where it is."""
    _known(name)
    async with runtime.db.write() as session:
        gone = await session.execute(delete(Secret).where(*_mine(me, name)))
    if not gone.rowcount:
        raise not_found("key")


def web_address(typed: str) -> httpx2.URL:
    """A whole http or https address. Raises ValueError, which says what is wrong with any other."""
    try:
        url = httpx2.URL(typed.strip())
    except httpx2.InvalidURL:
        url = httpx2.URL()
    if url.scheme not in ("http", "https") or not url.host:
        raise ValueError("Give the whole address, beginning with https:// or http://.")
    if url.userinfo:
        raise ValueError("Podium does not open addresses with a user name or password in them.")
    return url


def _known(name: str) -> Service:
    if name not in SERVICES:
        raise not_found("key")
    return SERVICES[name]


def _mine(me: Identity, name: str) -> tuple:
    return Secret.user_id == me.user_id, Secret.name == name


def _from_environment(service: Service) -> str:
    if not service.variable or (settings.hosted and not service.lent):
        return ""
    return environment_value(service.variable)


def _checked(service: Service, value: str) -> str:
    if len(value) > LONGEST:
        raise invalid("This is too long. Copy only the key or the address.")
    if service.is_address:
        try:
            return str(web_address(value).copy_with(query=None, fragment=None)).rstrip("/")
        except ValueError as error:
            raise invalid(str(error)) from error
    if not value:
        raise invalid("Enter the key first.")
    if not value.isascii() or not value.isprintable() or " " in value:  # it could not be sent in a header
        raise invalid("A key has no spaces and no special letters. Copy it once more.")
    return value
