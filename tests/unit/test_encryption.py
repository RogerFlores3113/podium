"""Secrets at rest: the key file on a personal computer, KMS when hosted, old rows still readable."""

import base64

import pytest

from app import appkey, paths
from app.services import encryption


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths.settings, "podium_data_dir", tmp_path)
    monkeypatch.setattr(encryption.settings, "kms_key_id", "")
    appkey.forget_cached_key()
    yield tmp_path
    appkey.forget_cached_key()


def test_a_secret_comes_back_the_same_and_is_not_stored_readable():
    cipher = encryption.encrypt("sk-secret-värde")
    assert b"sk-secret" not in cipher
    assert base64.b64encode(b"sk-secret") not in cipher
    assert encryption.decrypt(cipher) == "sk-secret-värde"


def test_the_same_secret_encrypts_differently_each_time():
    assert encryption.encrypt("same") != encryption.encrypt("same")


def test_rows_from_before_the_key_file_existed_can_still_be_read():
    assert encryption.decrypt(base64.b64encode(b"sk-old-style")) == "sk-old-style"


def test_a_secret_that_cannot_be_read_says_so(data_dir):
    cipher = encryption.encrypt("sk-secret")
    (data_dir / "app.key").unlink()
    appkey.forget_cached_key()
    with pytest.raises(encryption.UnreadableSecret):
        encryption.decrypt(cipher)
    with pytest.raises(encryption.UnreadableSecret):
        encryption.decrypt(b"\x00\x01\x02 not a secret \xff")


class FakeKms:
    """Reverses bytes, which is enough to show who encrypted what."""

    def encrypt(self, KeyId, Plaintext):
        return {"CiphertextBlob": b"\x01\x02" + Plaintext[::-1]}

    def decrypt(self, CiphertextBlob):
        if not CiphertextBlob.startswith(b"\x01\x02"):
            raise RuntimeError("InvalidCiphertextException")
        return {"Plaintext": CiphertextBlob[2:][::-1]}


def test_hosted_secrets_go_through_kms(monkeypatch):
    monkeypatch.setattr(encryption.settings, "kms_key_id", "key-1")
    monkeypatch.setattr(encryption, "_kms", lambda: FakeKms())
    cipher = encryption.encrypt("sk-hosted")
    assert cipher == b"\x01\x02" + b"sk-hosted"[::-1]
    assert encryption.decrypt(cipher) == "sk-hosted"


def test_a_kms_key_that_is_gone_is_an_unreadable_secret(monkeypatch):
    monkeypatch.setattr(encryption.settings, "kms_key_id", "key-1")
    monkeypatch.setattr(encryption, "_kms", lambda: FakeKms())
    with pytest.raises(encryption.UnreadableSecret):
        encryption.decrypt(b"\x09\x09 from a deleted key")


@pytest.mark.parametrize(("secret", "hint"), [("sk-ant-1234567890abcd", "abcd"), ("short", ""), ("", "")])
def test_a_hint_shows_the_last_four_characters_of_long_secrets_only(secret, hint):
    assert encryption.hint(secret) == hint
