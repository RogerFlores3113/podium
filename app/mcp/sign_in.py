"""Signing in to tool servers with OAuth.

The library speaks the protocol. Podium keeps what it has to remember, encrypted, and knows which person
is asking. Like connection.py, this module is loaded when it is needed.
"""

import asyncio
import uuid
from datetime import timedelta
from functools import lru_cache, partial

from cryptography.fernet import Fernet, InvalidToken
from mcp.client.oauth import (
    AuthContext,
    Challenge,
    OAuthApp,
    OAuthError,
    OAuthUnavailableError,
    PreRegistrationRequiredError,
    RegisteredClient,
    ServerSettings,
    UserAuth,
)
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.config import environment_value
from app.db import Database, now
from app.errors import Problem
from app.mcp.connection import CONNECT, http_client
from app.models import McpServer, SignIn
from app.services.encryption import UnreadableSecret, decrypt, encrypt

GOODBYE = 5  # seconds for telling a server that its tokens are no longer needed


class SignIns:
    """Everybody's sign-ins. Each belongs to one person and one of their servers."""

    def __init__(self, db: Database) -> None:
        self._store = Store(db)
        self._app = OAuthApp(
            "Podium",
            store=self._store,
            client_metadata_url=environment_value("PODIUM_CLIENT_ID_URL") or None,
            server_settings=self._settings,
            http_client_factory=partial(http_client, timeout=CONNECT),
        )

    def auth(self, server: McpServer) -> UserAuth:
        """Signs every request to the server, and gets a new token when the old one ends."""
        return self._app.auth(server.url, user_id=server.user_id, account=str(server.id))

    async def begin(
        self, server: McpServer, challenge: Challenge | None, origin: str, client: tuple[str, str | None] | None
    ) -> str:
        """The address where the person signs in. `client` is an id and a secret they got from the service.

        The service sends the browser back to a page of the interface at `origin`.
        """
        auth = self.auth(server)
        try:
            if client:
                await self._keep_client(server, (await auth.discover()).authorization_server.issuer, *client)
            request = await auth.start_authorization(
                challenge,
                session_id=server.user_id,
                data={"server": str(server.id)},
                redirect_uri=f"{origin}/sign-in/finish/{{issuer_hash}}",
            )
        except OAuthError as error:
            raise _why_not(error) from error
        return request.url

    async def finish(self, user_id: str, address: str) -> tuple[uuid.UUID, str, bool]:
        """Takes the address the browser came back to. Gives the server, the address the sign-in is for, and
        whether this happened before.

        Only the person who began a sign-in can finish it.
        """
        try:
            result = await self._app.finish_authorization(address, user_id=user_id, session_id=user_id)
        except OAuthUnavailableError as error:
            raise _no_answer() from error
        except OAuthError as error:
            raise Problem(409, "sign_in_failed", _FAILED.get(error.reason, _TOO_LATE), str(error)) from error
        return uuid.UUID(result.data["server"]), result.server_url, result.repeated

    async def forget(self, server: McpServer) -> None:
        """Tells the service as well, unless it takes too long. Here the tokens are gone in any case."""
        auth = self.auth(server)
        try:
            async with asyncio.timeout(GOODBYE):
                await auth.delete_tokens()
        except TimeoutError:
            await auth.delete_tokens(revoke=False)

    async def forget_client(self, server: McpServer) -> None:
        """Deletes the client ID and secret the person entered."""
        key = _client_key(str(server.id))
        while (value := await self._store.get(key)) and not await self._store.compare_and_set(key, value, None, None):
            pass

    async def _keep_client(self, server: McpServer, issuer: str, client_id: str, secret: str | None) -> None:
        await self.forget_client(server)
        client = RegisteredClient(issuer=issuer, client_id=client_id, client_secret=secret or None)
        await self._store.compare_and_set(_client_key(str(server.id)), None, client.model_dump_json(), None)

    async def _settings(self, about: AuthContext) -> ServerSettings | None:
        value = await self._store.get(_client_key(about.account))
        return ServerSettings(client=RegisteredClient.model_validate_json(value)) if value else None


_TOO_LATE = "This sign-in can no longer be finished. Begin again in the settings."
_FAILED = {
    "access_denied": "The sign-in was declined, so nothing changed.",
    "client_rejected": "The service did not accept the client ID or its secret. Check them, then begin again.",
}


def _why_not(error: OAuthError) -> Problem:
    """Why a sign-in cannot even begin."""
    if isinstance(error, OAuthUnavailableError):
        return _no_answer()
    # Where a server describes no sign-in, the library guesses an address for it. Nothing there: there is none.
    guessed = error.response is not None and error.response.status_code == 404
    if isinstance(error, PreRegistrationRequiredError) and not guessed:
        message = "This service has to know Podium first. Register an app there, and enter its client ID here."
        return Problem(409, "client_needed", message, redirect_uri=error.redirect_uri)
    message = "This server offers no sign-in that Podium can use. If you have a key for it, add it as a header."
    return Problem(409, "no_sign_in", message, str(error))


def _no_answer() -> Problem:
    return Problem(502, "sign_in_unavailable", "The sign-in does not answer. Try again later.")


class Store:
    """The library's memory, in our database. Every value can hold a token, so all of them are encrypted."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self, key: object) -> str | None:
        _, value = await self._find(str(key))
        return value

    async def compare_and_set(self, key: object, expected: str | None, value: str | None, ttl: int | None) -> bool:
        """Writes only for the one who knows the latest value, because two calls may renew the same token."""
        key = str(key)
        cipher, current = await self._find(key)
        if current != expected:
            return False
        new = None if value is None else await asyncio.to_thread(_lock, value)
        ends = now() + timedelta(seconds=ttl) if ttl is not None else None
        as_it_was = (SignIn.key == key) & (SignIn.cipher == cipher)
        try:
            async with self._db.write() as session:
                if cipher is None:
                    session.add(SignIn(key=key, cipher=new, expires_at=ends))
                    return True
                change = update(SignIn).values(cipher=new, expires_at=ends) if new else delete(SignIn)
                return (await session.execute(change.where(as_it_was))).rowcount == 1
        except IntegrityError:  # somebody else was first
            return False

    async def _find(self, key: str) -> tuple[bytes | None, str | None]:
        """What is stored, and what it says. One that has ended or cannot be read says nothing."""
        async with self._db.read() as session:
            row = await session.scalar(select(SignIn).where(SignIn.key == key))
        if row is None:
            return None, None
        if row.expires_at and row.expires_at <= now():
            return row.cipher, None
        try:
            return row.cipher, await asyncio.to_thread(_unlock, row.cipher)
        except UnreadableSecret:
            return row.cipher, None


def _lock(value: str) -> bytes:
    """Each value gets a key of its own, and only that is given to `encrypt`: KMS takes 4,096 bytes at most, and
    tokens are often longer."""
    key = Fernet.generate_key()
    sealed_key = encrypt(key.decode())
    return len(sealed_key).to_bytes(2) + sealed_key + Fernet(key).encrypt(value.encode())


@lru_cache(maxsize=1_000)
def _unlock(cipher: bytes) -> str:
    """Remembered, because tokens are read for every request, and hosted Podium has to ask KMS for the key."""
    end = 2 + int.from_bytes(cipher[:2])
    try:
        return Fernet(decrypt(cipher[2:end])).decrypt(cipher[end:]).decode()
    except (ValueError, InvalidToken) as error:
        raise UnreadableSecret from error


def _client_key(server_id: str) -> str:
    return f"client/{server_id}"
