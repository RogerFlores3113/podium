"""Encryption of stored secrets: provider keys, tool server credentials, search keys."""

import base64
import binascii
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app import appkey
from app.config import settings
from app.errors import Problem

_LOCAL = b"v1:"
# What KMS says when it will never open a secret again. Everything else passes: no network, too many requests.
_GONE = {
    "InvalidCiphertextException",
    "IncorrectKeyException",
    "NotFoundException",
    "DisabledException",
    "KMSInvalidStateException",
    "ValidationException",
}


class UnreadableSecret(Exception):
    """The secret was encrypted with a key that is gone. The person has to enter it again."""


@lru_cache(maxsize=1)
def _kms():
    import boto3

    return boto3.client("kms", region_name=settings.aws_default_region)


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(appkey.derive("secrets")))


def encrypt(secret: str) -> bytes:
    """Encrypt with KMS when hosted, else with this install's app key."""
    if settings.kms_key_id:
        return _kms().encrypt(KeyId=settings.kms_key_id, Plaintext=secret.encode())["CiphertextBlob"]
    return _LOCAL + _fernet().encrypt(secret.encode())


def decrypt(cipher: bytes) -> str:
    """The secret, whichever way it was stored. Raises UnreadableSecret when its key is gone, and a Problem when
    KMS does not answer now: nobody should enter a key again because of that."""
    try:
        if cipher.startswith(_LOCAL):
            return _fernet().decrypt(cipher[len(_LOCAL) :]).decode()
        if settings.kms_key_id:
            return _opened_by_kms(cipher).decode()
        return base64.b64decode(cipher, validate=True).decode()  # local rows from before the app key existed
    except (InvalidToken, binascii.Error, UnicodeDecodeError) as error:
        raise UnreadableSecret from error


def _opened_by_kms(cipher: bytes) -> bytes:
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        return _kms().decrypt(CiphertextBlob=cipher)["Plaintext"]
    except (BotoCoreError, ClientError) as error:
        if isinstance(error, ClientError) and error.response["Error"]["Code"] in _GONE:
            raise UnreadableSecret from error
        message = "Podium cannot open your saved keys at the moment. Try again in a minute."
        raise Problem(503, "keys_unreachable", message) from error


def hint(secret: str) -> str:
    """The last four characters, to tell keys apart. Nothing for a secret short enough to guess from it."""
    return secret[-4:] if len(secret) >= 12 else ""
