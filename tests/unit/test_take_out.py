"""Taking an account out of a database, also of the Podium before this one, without signing in."""

import asyncio

import httpx2
import pytest

from app import config
from app.auth import new_session
from app.main import create_app
from app.runtime import Runtime
from scripts import take_out
from tests.conftest import needs_postgres
from tests.unit.test_schema import old_database

pytestmark = needs_postgres


@pytest.fixture
async def old_url(postgres_url):
    await (await old_database(postgres_url)).close()
    return postgres_url


async def test_without_a_name_the_accounts_are_listed_and_nothing_is_written(old_url, tmp_path, capsys):
    assert await take_out.run(old_url, None, tmp_path / "out.zip") == 0
    assert capsys.readouterr().out.splitlines() == ["a@example.com  1 chat"]
    assert not (tmp_path / "out.zip").exists()


@pytest.mark.parametrize("who", ["A@example.com", "user_abc"])
async def test_an_account_moves_from_the_old_database_into_podium_on_a_computer(old_url, tmp_path, monkeypatch, who):
    package = tmp_path / "out.zip"
    assert await take_out.run(old_url, who, package) == 0
    assert package.stat().st_mode & 0o077 == 0

    monkeypatch.setattr(config.settings, "podium_mode", "local")
    monkeypatch.setattr(config.settings, "podium_database_url", "")
    async with Runtime(port=7635).running() as runtime:
        app = create_app(runtime.port)
        app.state.runtime = runtime
        about = {"base_url": "http://127.0.0.1:7635/api", "headers": {"Authorization": f"Bearer {new_session()}"}}
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), **about) as browser:
            found = (await browser.post("/imports", files={"file": ("out.zip", package.read_bytes())})).json()
            async with asyncio.timeout(15):
                while found["state"] == "working":
                    await asyncio.sleep(0.01)
                    found = (await browser.get(f"/imports/{found['id']}")).json()
            chat = (await browser.get("/chats")).json()["chats"][0]
            messages = (await browser.get(f"/chats/{chat['id']}")).json()["messages"]
    assert (found["source"], found["state"], found["chats"], found["memories"]) == ("podium", "done", 1, 1)
    assert chat["title"] == "Lease"
    assert [message["role"] for message in messages] == ["user", "assistant", "user"]
    assert [part["type"] for part in messages[1]["parts"]] == ["text", "tool", "text"]
    assert messages[1]["parts"][1]["output"] == "sixty days"


async def test_a_name_nobody_has_and_a_file_that_is_there_are_refused(old_url, tmp_path, capsys):
    target = tmp_path / "out.zip"
    assert await take_out.run(old_url, "b@example.com", target) == 1
    assert "Nobody is called b@example.com" in capsys.readouterr().err
    target.write_text("kept")
    assert await take_out.run(old_url, "user_abc", target) == 1
    assert "There is a file" in capsys.readouterr().err
    assert target.read_text() == "kept"
