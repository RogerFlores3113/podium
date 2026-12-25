"""Modules from the person's own folder."""

import os

import pytest

from app import config

CODE = "export default () => ({ name: 'Mine', fills: {} })"


@pytest.fixture
def folder(runtime):
    folder = runtime.data_dir / "modules"
    folder.mkdir()
    return folder


@pytest.fixture
async def key(client) -> str:
    return (await client.get("/api/me")).json()["files_key"]


async def test_files_in_the_folder_are_listed_and_loaded(client, folder, key):
    (folder / "word-count.js").write_text(CODE)
    (folder / "another.js").write_text(CODE)
    listed = (await client.get("/api/modules")).json()
    assert listed["folder"] == str(folder)
    assert [module["name"] for module in listed["modules"]] == ["another", "word-count"]
    del client.headers["Authorization"]  # a script is loaded without it
    answer = await client.get("/api/modules/word-count.js", params={"key": key})
    assert (answer.status_code, answer.text) == (200, CODE)
    assert answer.headers["content-type"].startswith("text/javascript")
    assert (answer.headers["cache-control"], answer.headers["x-content-type-options"]) == ("no-cache", "nosniff")


async def test_a_changed_file_has_another_version(client, folder):
    async def version():
        [module] = (await client.get("/api/modules")).json()["modules"]
        return module["version"]

    (folder / "a.js").write_text(CODE)
    before = await version()
    assert await version() == before
    os.utime(folder / "a.js", ns=(1, 1))
    assert await version() != before


async def test_without_a_folder_there_are_none(client, runtime):
    assert (await client.get("/api/modules")).json()["modules"] == []
    assert not (runtime.data_dir / "modules").exists()


async def test_nothing_else_is_given_out(client, folder, key, runtime):
    (folder / "notes.txt").write_text("private")
    (folder / "odd name.js").write_text(CODE)
    (folder / "folder.js").mkdir()
    (runtime.data_dir / "outside.js").write_text("private")
    assert (await client.get("/api/modules")).json()["modules"] == []
    for name in ("notes.txt", "odd%20name.js", "folder.js", "missing.js", "..%2Foutside.js", "%2e%2e%2foutside.js"):
        answer = await client.get(f"/api/modules/{name}", params={"key": key})
        assert answer.status_code == 404, name
        assert "private" not in answer.text


async def test_strangers_get_neither_the_list_nor_a_file(visitor, folder):
    (folder / "a.js").write_text(CODE)
    assert (await visitor.get("/api/modules")).status_code == 401
    for key in ("", "wrong"):
        assert (await visitor.get("/api/modules/a.js", params={"key": key})).status_code == 401


async def test_hosted_podium_has_no_folder_for_them(client, folder, key, monkeypatch):
    (folder / "a.js").write_text(CODE)
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    assert (await client.get("/api/modules/a.js", params={"key": key})).status_code == 404
