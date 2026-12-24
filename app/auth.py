"""Who is asking.

On a personal computer there is one user. Their browser holds a session token it got for a launch
code (from the `podium` command) or for the password. Tokens go in a header, never in a cookie:
cookies are shared by every port of 127.0.0.1, so any other local app would receive them.

Hosted Podium accepts Clerk tokens and its own guest tokens.
"""

import asyncio
import hashlib
import hmac
import time
import uuid
from base64 import b64encode
from collections import deque
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

from sqlalchemy.dialects import postgresql, sqlite

from app import appkey
from app.config import settings
from app.db import Database
from app.errors import Problem, signed_out
from app.models import LOCAL_USER, User

DAY = 24 * 3600
SESSION_SECONDS = 400 * DAY
GUEST = "guest_"
CLERK_SECONDS = 5  # everybody who comes in waits for the same answer


@dataclass(frozen=True, slots=True)
class Identity:
    user_id: str
    guest: bool = False


def _session_purpose() -> str:
    return f"session:{_mark_of_password()}"


def files_purpose() -> str:
    """For the key in the addresses of pictures and other files."""
    return f"files:{_mark_of_password()}"


def _mark_of_password() -> str:
    """Changing the password makes everything worthless that was signed before."""
    return hashlib.sha256(settings.podium_password.encode()).hexdigest()


def new_session() -> str:
    return appkey.sign(_session_purpose(), {"user": LOCAL_USER}, SESSION_SECONDS)


class SignInDesk:
    """Exchanges a launch code or the password for a session. After too many wrong passwords it takes none for
    a while. Codes are too long to guess, so they do not count, and the owner can always come in with one."""

    WRONG_TRIES, WINDOW = 10, 5 * 60

    def __init__(self) -> None:
        self._used_codes: dict[str, float] = {}
        self._wrong: deque[float] = deque(maxlen=self.WRONG_TRIES)

    def with_code(self, code: str) -> str:
        payload = appkey.verify("launch", code)
        if payload is None or payload["once"] in self._used_codes:
            raise signed_out("This link was used already or is too old. Run podium open to get a new one.")
        self._used_codes = {once: end for once, end in self._used_codes.items() if end > time.time()}
        self._used_codes[payload["once"]] = payload["exp"]
        return new_session()

    def with_password(self, password: str) -> str:
        self._check_tries()
        expected = settings.podium_password
        if not expected or not hmac.compare_digest(password.encode(), expected.encode()):
            self._wrong.append(time.monotonic())
            raise signed_out("That password is not right.")
        self._wrong.clear()
        return new_session()

    def _check_tries(self) -> None:
        if len(self._wrong) == self.WRONG_TRIES and (wait := self._wrong[0] + self.WINDOW - time.monotonic()) > 0:
            message = "Too many wrong tries. Wait a few minutes, then try again."
            raise Problem(429, "too_many_tries", message, retry_after=int(wait) + 1)


async def identify(token: str) -> Identity:
    """The person behind a bearer token. Raises signed_out when there is none."""
    if not settings.hosted:
        if appkey.verify(_session_purpose(), token) is None:
            raise signed_out()
        return Identity(LOCAL_USER)
    return await asyncio.to_thread(_identify_hosted, token)


def _identify_hosted(token: str) -> Identity:
    import jwt

    try:
        issued_by = jwt.get_unverified_header(token).get("alg")
        if issued_by == "HS256" and settings.guest_jwt_secret:
            claims = jwt.decode(token, settings.guest_jwt_secret, algorithms=["HS256"])
            if claims.get("is_guest") and str(claims.get("sub", "")).startswith(GUEST):
                return Identity(claims["sub"], guest=True)
        elif issued_by == "RS256":
            key = _clerk_keys().get_signing_key_from_jwt(token).key
            # Clerk signs tokens for other services with the same key. Those name an audience, session tokens do
            # not, and PyJWT refuses an audience it was not told about. Two seconds allow for clocks that disagree.
            claims = jwt.decode(token, key, algorithms=["RS256"], leeway=2, options={"require": ["exp"]})
            if subject := claims.get("sub"):
                return Identity(subject)
    except jwt.PyJWKClientConnectionError as error:
        message = "Podium cannot check your sign-in at the moment. Try again in a minute."
        raise Problem(503, "sign_in_unreachable", message) from error
    except jwt.PyJWTError as error:
        raise signed_out() from error
    raise signed_out()


def clerk_host() -> str:
    """Where Clerk answers for this Podium: its scripts, its sign-in and its public keys. Empty without accounts."""
    return urlsplit(settings.clerk_jwks_url).hostname or ""


def clerk_key() -> str:
    """Clerk's publishable key, for the page. It is no secret and only spells the host in another way."""
    host = clerk_host()
    if not host:
        return ""
    kind = "test" if host.endswith(".clerk.accounts.dev") else "live"
    return f"pk_{kind}_{b64encode(f'{host}$'.encode()).decode().rstrip('=')}"


@lru_cache(maxsize=1)
def _clerk_keys():
    import jwt

    return jwt.PyJWKClient(settings.clerk_jwks_url, timeout=CLERK_SECONDS)


async def new_guest(db: Database) -> tuple[str, float]:
    """A guest and their token, with the time it ends."""
    import jwt

    user_id = f"{GUEST}{uuid.uuid4()}"
    async with db.write() as session:
        session.add(User(clerk_id=user_id, is_guest=True))
    ends = time.time() + settings.guest_session_duration_hours * 3600
    claims = {"sub": user_id, "is_guest": True, "iat": time.time(), "exp": ends}
    return jwt.encode(claims, settings.guest_jwt_secret, algorithm="HS256"), ends


async def ensure_user(db: Database, identity: Identity) -> None:
    """Give a person their row the first time they are seen."""
    insert = sqlite.insert if db.is_sqlite else postgresql.insert
    async with db.write() as session:
        await session.execute(
            insert(User)
            .values(clerk_id=identity.user_id, is_guest=identity.guest)
            .on_conflict_do_nothing(index_elements=["clerk_id"])
        )
