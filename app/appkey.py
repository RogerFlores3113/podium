"""The secret that belongs to this install, and what is signed with it.

One random key sits in the data folder. Session tokens, launch links and file links are
signed with it, and stored secrets are encrypted with a key derived from it.
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from app import paths
from app.config import settings

_KEY_BYTES = 32
_cached: bytes | None = None


class BadAppKey(RuntimeError):
    """The key file exists but does not hold a key. Replacing it would lose every stored secret."""


def forget_cached_key() -> None:
    global _cached
    _cached = None


def app_key() -> bytes:
    """This install's key, made on first use. Hosted installs share one through `PODIUM_SECRET_KEY`."""
    global _cached
    if _cached is None:
        _cached = _from_environment() or _from_file()
    return _cached


def _from_environment() -> bytes | None:
    if not settings.podium_secret_key:
        return None
    return hashlib.sha256(settings.podium_secret_key.encode()).digest()


def _from_file() -> bytes:
    path = paths.data_dir() / "app.key"
    if not path.exists():
        _write_new_key(path)
    key = path.read_bytes()
    if len(key) != _KEY_BYTES:
        raise BadAppKey(f"{path} is damaged. Restore it from a backup, or delete it and enter your keys again.")
    return key


def _write_new_key(path: Path) -> None:
    """Whole or not at all, and never over a key that another start made a moment ago."""
    draft = path.with_name(f".app.key.{secrets.token_hex(4)}")
    with os.fdopen(os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as file:
        file.write(secrets.token_bytes(_KEY_BYTES))
        file.flush()
        os.fsync(file.fileno())
    try:
        os.link(draft, path)
    except FileExistsError:
        pass
    except OSError:  # a file system without links
        if not path.exists():
            draft.rename(path)
    finally:
        draft.unlink(missing_ok=True)


def derive(purpose: str) -> bytes:
    """A separate key for each use, so a signature for one purpose means nothing for another."""
    return hmac.new(app_key(), purpose.encode(), hashlib.sha256).digest()


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(purpose: str, payload: dict, seconds: float, since: float | None = None) -> str:
    """A token that proves this install issued `payload` for `purpose`, for a limited time. With the same `since`
    it is the same token again."""
    ends = (time.time() if since is None else since) + seconds
    body = _encode(json.dumps({**payload, "exp": ends}, separators=(",", ":")).encode())
    return f"{body}.{_encode(hmac.new(derive(purpose), body.encode(), hashlib.sha256).digest())}"


def verify(purpose: str, token: str) -> dict | None:
    """The payload of a token that is genuine, for this purpose and not expired. Else None."""
    if not token.isascii():
        return None
    body, _, signature = token.partition(".")
    expected = _encode(hmac.new(derive(purpose), body.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(signature.encode(), expected.encode()):
        return None
    payload = json.loads(_decode(body))
    return payload if payload["exp"] > time.time() else None
