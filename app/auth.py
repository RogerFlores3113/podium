"""Who is asking.

On a personal computer there is one user. Their browser holds a session token it got for a launch
code (from the `podium` command) or for the password. Tokens go in a header, never in a cookie:
cookies are shared by every port of 127.0.0.1, so any other local app would receive them.

Hosted Podium accepts Clerk tokens and its own guest tokens.
"""

import asyncio
import hashlib
import hmac
import secrets
import time
import uuid
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy.dialects import postgresql, sqlite

from app import appkey
from app.config import settings
from app.db import Database
from app.errors import Problem, signed_out
from app.models import LOCAL_USER, User

SESSION_SECONDS = 400 * 24 * 3600
LAUNCH_SECONDS = 5 * 60
GUEST = "guest_"


@dataclass(frozen=True, slots=True)
class Identity:
    user_id: str
    guest: bool = False


def _session_purpose() -> str:
    """Changing the password makes every older token worthless."""
    return "session:" + hashlib.sha256(settings.podium_password.encode()).hexdigest()


def new_session() -> str:
    return appkey.sign(_session_purpose(), {"user": LOCAL_USER}, SESSION_SECONDS)


def new_launch_code() -> str:
    """Made by the `podium` command, which can read the app key, and good for one sign-in."""
    return appkey.sign("launch", {"once": secrets.token_urlsafe(16)}, LAUNCH_SECONDS)


class SignInDesk:
    """Exchanges a launch code or the password for a session. Refuses after too many wrong tries."""

    WRONG_TRIES, WINDOW = 10, 5 * 60

    def __init__(self) -> None:
        self._used_codes: dict[str, float] = {}
        self._wrong: deque[float] = deque(maxlen=self.WRONG_TRIES)

    def with_code(self, code: str) -> str:
        self._check_tries()
        payload = appkey.verify("launch", code)
        if payload is None or payload["once"] in self._used_codes:
            raise self._refuse("This link was used already or is too old. Run podium open to get a new one.")
        self._used_codes = {once: end for once, end in self._used_codes.items() if end > time.time()}
        self._used_codes[payload["once"]] = payload["exp"]
        return new_session()

    def with_password(self, password: str) -> str:
        self._check_tries()
        expected = settings.podium_password
        if not expected or not hmac.compare_digest(password.encode(), expected.encode()):
            raise self._refuse("That password is not right.")
        self._wrong.clear()
        return new_session()

    def _check_tries(self) -> None:
        if len(self._wrong) == self.WRONG_TRIES and (wait := self._wrong[0] + self.WINDOW - time.monotonic()) > 0:
            message = "Too many wrong tries. Wait a few minutes, then try again."
            raise Problem(429, "too_many_tries", message, retry_after=int(wait) + 1)

    def _refuse(self, message: str) -> Problem:
        self._wrong.append(time.monotonic())
        return signed_out(message)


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
            # Clerk's session tokens carry no audience. Two seconds allow for clocks that disagree.
            claims = jwt.decode(token, key, algorithms=["RS256"], leeway=2, options={"verify_aud": False})
            if subject := claims.get("sub"):
                return Identity(subject)
    except jwt.PyJWTError as error:
        raise signed_out() from error
    raise signed_out()


@lru_cache(maxsize=1)
def _clerk_keys():
    import jwt

    return jwt.PyJWKClient(settings.clerk_jwks_url)


async def new_guest(db: Database) -> tuple[str, float]:
    """A guest and their token, with the time it ends."""
    import jwt

    if not settings.guest_jwt_secret:
        raise Problem(503, "no_guests", "Trying Podium without an account is switched off.")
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
