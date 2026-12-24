"""The data folder, the app key and everything signed with it."""

import os
import stat
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from filelock import Timeout

from app import appkey, paths


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(paths.settings, "podium_data_dir", tmp_path / "podium")
    appkey.forget_cached_key()
    yield tmp_path / "podium"
    appkey.forget_cached_key()


def mode_of(path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def test_the_data_folder_is_created_for_its_owner_only(data_dir):
    assert paths.data_dir() == data_dir
    assert mode_of(data_dir) == 0o700


def test_without_an_override_the_data_folder_is_the_platform_one(monkeypatch, tmp_path):
    monkeypatch.setattr(paths.settings, "podium_data_dir", None)
    monkeypatch.setattr(paths, "user_data_dir", lambda *a, **k: str(tmp_path / "platform"))
    assert paths.data_dir() == tmp_path / "platform"


def test_the_app_key_is_made_once_and_only_its_owner_can_read_it(data_dir):
    first = appkey.app_key()
    appkey.forget_cached_key()
    assert appkey.app_key() == first
    assert len(first) == 32
    assert mode_of(data_dir / "app.key") == 0o600


def test_starts_at_the_same_moment_agree_on_one_key(data_dir):
    folder = paths.data_dir()
    with ThreadPoolExecutor(8) as starts:
        keys = set(starts.map(lambda _: appkey._from_file(), range(8)))
    assert len(keys) == 1
    assert [file.name for file in folder.iterdir()] == ["app.key"]


def test_a_crash_while_the_key_is_written_leaves_no_half_key(data_dir, monkeypatch):
    def crash(_handle):
        raise OSError("power cut")

    monkeypatch.setattr(os, "fsync", crash)
    with pytest.raises(OSError, match="power cut"):
        appkey.app_key()
    assert not (data_dir / "app.key").exists()
    monkeypatch.undo()


def test_a_file_system_without_links_gets_a_key_too(data_dir, monkeypatch):
    def refuse(*_):
        raise PermissionError("links are not supported")

    monkeypatch.setattr(os, "link", refuse)
    assert len(appkey.app_key()) == 32
    assert [file.name for file in data_dir.iterdir()] == ["app.key"]


def test_only_one_podium_holds_the_data_folder(data_dir):
    with paths.folder_lock().acquire(blocking=False), pytest.raises(Timeout):
        paths.folder_lock().acquire(blocking=False)
    with paths.folder_lock().acquire(blocking=False):
        assert (data_dir / "podium.lock").exists()


def test_a_damaged_app_key_file_is_reported_instead_of_replaced(data_dir):
    paths.data_dir()
    (data_dir / "app.key").write_bytes(b"short")
    with pytest.raises(appkey.BadAppKey):
        appkey.app_key()
    assert (data_dir / "app.key").read_bytes() == b"short"


def test_a_signed_token_gives_back_what_was_signed(data_dir):
    token = appkey.sign("session", {"sub": "local"}, seconds=60)
    assert appkey.verify("session", token)["sub"] == "local"


def test_a_token_is_refused_for_another_purpose_after_expiry_or_when_changed(data_dir):
    token = appkey.sign("session", {"sub": "local"}, seconds=60)
    assert appkey.verify("launch", token) is None
    assert appkey.verify("session", token[:-2] + "xx") is None
    assert appkey.verify("session", "not-a-token") is None
    assert appkey.verify("session", "") is None
    assert appkey.verify("session", "\ud800.x") is None
    old = appkey.sign("session", {"sub": "local"}, seconds=-1)
    assert appkey.verify("session", old) is None


def test_a_token_from_another_install_is_refused(data_dir):
    token = appkey.sign("session", {"sub": "local"}, seconds=60)
    (data_dir / "app.key").unlink()
    appkey.forget_cached_key()
    assert appkey.verify("session", token) is None


def test_tokens_expire_at_the_time_asked_for(data_dir):
    payload = appkey.verify("session", appkey.sign("session", {}, seconds=100))
    assert 95 <= payload["exp"] - time.time() <= 101
