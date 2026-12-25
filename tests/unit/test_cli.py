"""Starting Podium for real, as its own process."""

import asyncio
import os
import re
import signal
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx2
import pytest
from sqlalchemy import select

from app import appkey, cli, paths
from app.auth import new_session
from app.config import settings
from app.db import Database
from app.models import Connection, Message
from app.providers.base import TextDelta
from app.schema import prepare
from app.services import backup
from tests.fakes.scripted import ScriptedAdapter


def free_port() -> int:
    with cli.listen("127.0.0.1", 0) as listening:
        return listening.getsockname()[1]


class Started:
    def __init__(self, data_dir, *arguments, **environment):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "app.cli", "--no-browser", *arguments],
            env=os.environ | {"PODIUM_DATA_DIR": str(data_dir), **environment},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def read_link(self) -> str:
        for line in self.process.stdout:
            if found := re.search(r"http://127\.0\.0\.1:\d+/#code=\S+", line):
                return found[0]
        raise AssertionError("Podium ended without printing a link")

    def stop(self) -> int:
        self.process.send_signal(signal.SIGINT)
        return self.process.wait(timeout=10)


@pytest.fixture
def start(tmp_path):
    started = []

    def run(*arguments, **environment) -> Started:
        started.append(Started(tmp_path / "data", *arguments, **environment))
        return started[-1]

    yield run
    for podium in started:
        if podium.process.poll() is None:
            podium.process.kill()
        podium.process.wait()
        podium.process.stdout.close()


def sign_in(link: str) -> httpx2.Response:
    address, code = link.split("/#code=")
    return httpx2.post(f"{address}/api/session", json={"code": code}, trust_env=False)


def test_podium_starts_signs_in_and_stops_cleanly(start, tmp_path):
    podium = start("--port", str(free_port()))
    assert sign_in(podium.read_link()).status_code == 200
    assert (tmp_path / "data" / "port").exists()
    assert podium.stop() == 0
    assert "Traceback" not in podium.process.stdout.read()
    assert not (tmp_path / "data" / "port").exists()


def test_a_second_start_only_makes_a_new_link_to_the_first(start):
    port = str(free_port())
    first = start("--port", port)
    first_link = first.read_link()
    second = start("--port", str(free_port()))
    second_link = second.read_link()
    assert second.process.wait(timeout=10) == 0
    assert second_link.split("#")[0] == first_link.split("#")[0]
    assert sign_in(second_link).status_code == 200


def test_starts_at_the_same_moment_end_in_one_podium_with_a_link_for_each(start):
    port = str(free_port())
    several = [start("--port", port) for _ in range(4)]
    links = [podium.read_link() for podium in several]
    assert len({link.split("#")[0] for link in links}) == 1
    assert [sign_in(link).status_code for link in links] == [200] * 4
    limit = time.monotonic() + 10
    while (left := sum(podium.process.poll() is None for podium in several)) > 1 and time.monotonic() < limit:
        time.sleep(0.01)
    assert left == 1


def test_a_project_folder_cannot_choose_the_settings(tmp_path):
    """A cloned project's .env could otherwise set the key that signs sessions."""
    (tmp_path / ".env").write_text("PODIUM_SECRET_KEY=known\nPODIUM_ALLOWED_HOSTS=evil.example\n")
    code = "from app.config import settings; print([settings.podium_secret_key, settings.allowed_hosts])"
    environment = os.environ | {"PYTHONPATH": os.getcwd(), "PODIUM_DATA_DIR": str(tmp_path / "data")}
    run = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=environment, capture_output=True, text=True)
    assert run.stdout.strip() == "['', []]"


def test_open_says_so_when_podium_is_not_running(start):
    podium = start("--port", str(free_port()), "open")
    assert podium.process.wait(timeout=10) == 1
    assert "not running" in podium.process.stdout.read()


def test_another_program_on_the_port_never_gets_a_launch_code(start):
    """The impostor passes the health check on, but cannot prove it holds the app key."""
    asked = []

    class Impostor(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"version": "1.0.0", "proof": "made up"}')

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Impostor)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        podium = start("--port", str(server.server_port))
        link = podium.read_link()
    finally:
        server.shutdown()
        server.server_close()
    assert f":{server.server_port}/" not in link
    assert not any("code" in path for path in asked)
    assert sign_in(link).status_code == 200


def test_other_computers_are_let_in_only_with_a_password(start):
    refused = start("--host", "0.0.0.0", "--port", str(free_port()))
    assert refused.process.wait(timeout=10) == 1
    assert "PODIUM_PASSWORD" in refused.process.stdout.read()
    allowed = start("--host", "0.0.0.0", "--port", str(free_port()), PODIUM_PASSWORD="long enough")
    address = allowed.read_link().split("/#")[0]
    answer = httpx2.post(f"{address}/api/session", json={"password": "long enough"}, trust_env=False)
    assert answer.status_code == 200


def test_where_prints_the_data_folder(capsys, data_dir):
    assert cli.main(["where"]) == 0
    assert capsys.readouterr().out.strip() == str(data_dir)


def test_a_backup_can_be_made_while_podium_runs_and_restored_when_it_is_closed(start, tmp_path):
    podium = start("--port", str(free_port()))
    podium.read_link()
    saved = tmp_path / "saved.zip"
    made = start("backup", str(saved))
    assert made.process.wait(timeout=10) == 0
    told = made.process.stdout.read()
    assert str(saved) in told and "saved keys are not in it" in told
    refused = start("restore", str(saved))
    assert refused.process.wait(timeout=10) == 1
    assert "Podium is running" in refused.process.stdout.read()
    podium.stop()
    restored = start("restore", str(saved))
    assert restored.process.wait(timeout=10) == 0
    assert "before-restore" in restored.process.stdout.read()
    again = start("--port", str(free_port()))
    assert sign_in(again.read_link()).status_code == 200


def test_a_restore_that_was_killed_is_finished_by_the_next_start(start, tmp_path, data_dir):
    asyncio.run(prepared())
    (data_dir / "restoring").mkdir()
    os.replace(data_dir / "podium.db", data_dir / "restoring" / "podium.db")
    size = (data_dir / "restoring" / "podium.db").stat().st_size
    podium = start("--port", str(free_port()), PODIUM_DATA_DIR=str(data_dir))
    podium.read_link()
    assert (data_dir / "podium.db").stat().st_size >= size and not (data_dir / "restoring").exists()


def test_another_app_does_not_open_the_data_in_the_middle_of_a_restore(data_dir, monkeypatch, capsys):
    from app.mcp import stdio

    (paths.data_dir() / "restoring").mkdir()
    monkeypatch.setattr(stdio, "run", lambda: 0 if not (data_dir / "restoring").exists() else 7)
    with paths.folder_lock().acquire(blocking=False):
        assert cli.main(["mcp"]) == 1
    told = capsys.readouterr()
    assert "is being restored" in told.err and told.out == "", "stdout belongs to the other app"
    assert cli.main(["mcp"]) == 0
    assert capsys.readouterr().out == ""


def test_a_restore_that_cannot_go_on_does_not_start_an_empty_podium(monkeypatch, capsys):
    def held(_):
        raise PermissionError(13, "Another program holds this file")

    monkeypatch.setattr(backup, "finish_restore", held)
    assert cli.start("127.0.0.1", free_port(), browser=False) == 1
    assert "Another program holds this file" in capsys.readouterr().err


def test_stopping_a_backup_is_no_crash(tmp_path, monkeypatch, capsys):
    def stopped(*_):
        raise KeyboardInterrupt

    monkeypatch.setattr(backup, "save", stopped)
    assert cli.main(["backup", str(tmp_path)]) == 1
    assert capsys.readouterr().err == "Stopped before it was done.\n"


def test_a_backup_without_a_name_goes_into_the_current_folder(tmp_path, monkeypatch, capsys):
    asyncio.run(prepared())
    monkeypatch.chdir(tmp_path)
    assert cli.main(["backup"]) == 0
    (saved,) = tmp_path.glob("podium-backup-*.zip")
    assert str(saved) in capsys.readouterr().out


def test_a_backup_with_the_key_says_how_to_treat_it(tmp_path, capsys):
    asyncio.run(prepared())
    appkey.app_key()
    assert cli.main(["backup", "--with-key", str(tmp_path / "saved.zip")]) == 0
    assert "Anyone who has this file" in capsys.readouterr().out


@pytest.mark.parametrize("arguments", [["backup"], ["restore", "missing.zip"]])
def test_a_backup_or_restore_that_cannot_be_done_says_why(tmp_path, monkeypatch, capsys, arguments):
    monkeypatch.chdir(tmp_path)
    assert cli.main(arguments) == 1
    told = capsys.readouterr()
    assert told.err.startswith("There is no") and told.err.count("\n") == 1 and told.out == ""


def test_a_full_disk_is_told_in_a_sentence(tmp_path, monkeypatch, capsys):
    def full(*_, **__):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup, "save", full)
    assert cli.main(["backup", str(tmp_path)]) == 1
    assert "No space left on device" in capsys.readouterr().err


@pytest.mark.parametrize("arguments", [["backup"], ["restore", "saved.zip"]])
@pytest.mark.parametrize(
    ("setting", "value"), [("podium_mode", "hosted"), ("podium_database_url", "postgresql+asyncpg://db/podium")]
)
def test_only_the_database_in_the_data_folder_has_backups(monkeypatch, capsys, arguments, setting, value):
    monkeypatch.setattr(settings, setting, value)
    assert cli.main(arguments) == 1
    assert "another database" in capsys.readouterr().err


async def prepared() -> None:
    db = Database(settings.resolve_database_url(paths.data_dir()))
    await prepare(db)
    await db.close()


def test_hosted_mode_is_not_started_by_the_command(monkeypatch, capsys):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    assert cli.start("127.0.0.1", free_port(), browser=False) == 1
    assert "uvicorn" in capsys.readouterr().err


def test_the_next_port_is_used_when_the_usual_one_is_taken():
    port = free_port()
    with cli.listen("127.0.0.1", port) as first, cli.listen("127.0.0.1", port) as second:
        assert first.getsockname()[1] == port
        assert port < second.getsockname()[1] <= port + 9


def test_the_last_port_has_no_next_one():
    with cli.listen("127.0.0.1", cli.LAST_PORT), cli.listen("127.0.0.1", cli.LAST_PORT) as other:
        assert other.getsockname()[1] != cli.LAST_PORT


@pytest.mark.parametrize("port", ["99999", "-1", "web"])
def test_a_port_that_cannot_be_is_refused_with_a_sentence(capsys, port):
    with pytest.raises(SystemExit) as ended:
        cli.main([f"--port={port}"])
    assert ended.value.code == 2 and "Choose a number up to 65535" in capsys.readouterr().err


def test_an_address_of_another_computer_cannot_be_listened_on(monkeypatch, capsys):
    monkeypatch.setattr(settings, "podium_password", "a long password")
    assert cli.start("192.0.2.1", free_port(), browser=False) == 1
    assert "cannot listen on 192.0.2.1" in capsys.readouterr().err


async def test_ending_podium_saves_a_reply_that_is_still_being_written(monkeypatch):
    model = ScriptedAdapter()
    model.will(TextDelta("half"), asyncio.Event())
    monkeypatch.setattr("app.runs.reply.adapter_for", lambda _protocol: model)
    monkeypatch.setattr("app.main.settings.podium_password", "open sesame")
    monkeypatch.setattr(cli, "STOP_SECONDS", 30)
    listening = cli.listen("127.0.0.1", free_port())
    port = listening.getsockname()[1]
    server = cli._server(port)
    serving = asyncio.create_task(server.serve(sockets=[listening]))
    while not server.started:
        await asyncio.sleep(0.01)
    runtime = server.config.app.state.runtime
    async with runtime.db.write() as session:
        connection = Connection(
            user_id="local", name="A", preset="custom", protocol="openai-chat", base_url="http://model"
        )
        session.add(connection)
    headers = {"Authorization": f"Bearer {new_session()}"}
    body = {
        "chat_id": str(uuid.uuid4()),
        "message": {"id": str(uuid.uuid4()), "parts": [{"type": "text", "text": "Hi"}]},
        "replies": [{"id": str(uuid.uuid4()), "model": {"connection_id": str(connection.id), "model_id": "m"}}],
    }
    async with (
        httpx2.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers=headers, trust_env=False) as browser,
        browser.stream("POST", "/api/runs", json=body) as reply,
    ):
        lines = reply.aiter_lines()
        while "half" not in await anext(lines):
            pass
        server.should_exit = True
        async with asyncio.timeout(10):
            rest = [line async for line in lines if line]
            await serving
    assert '"status":"interrupted"' in rest[-2] and '"type":"end"' in rest[-1]
    database = Database(runtime.db.url)
    async with database.read() as session:
        kept = await session.scalar(select(Message).where(Message.role == "assistant"))
    await database.close()
    assert (kept.content, kept.status) == ("half", "interrupted")


@pytest.mark.parametrize(
    ("variables", "opens"),
    [({"DISPLAY": ":0"}, True), ({}, False), ({"DISPLAY": ":0", "SSH_CONNECTION": "x"}, False)],
)
def test_no_browser_is_opened_where_nobody_would_see_it(monkeypatch, variables, opens):
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_CONNECTION", "CI"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    assert cli.can_open_browser() is opens


def test_over_ssh_the_way_in_is_printed(monkeypatch, capsys):
    monkeypatch.setenv("SSH_CONNECTION", "10.0.0.1 50000 10.0.0.2 22")
    cli.show(7635, browser=True)
    printed = capsys.readouterr().out
    assert "/#code=" in printed and "ssh -L 7635:127.0.0.1:7635" in printed


@pytest.mark.parametrize(
    ("version", "faulty"),
    [((3, 45, 1), True), ((3, 44, 6), False), ((3, 50, 7), False), ((3, 51, 2), True), ((3, 51, 3), False)],
)
def test_versions_of_sqlite_with_the_wal_fault_are_known(version, faulty):
    assert cli.has_wal_fault(version) is faulty


def test_podium_has_little_to_do_before_it_is_ready(start):
    """scripts/measure.py has the goal of one second. Here other tests run at the same time, so this counts how long
    the processor works for it."""

    def work() -> float:
        before = os.times()
        podium = start("--port", str(free_port()))
        podium.read_link()
        podium.stop()
        after = os.times()
        return after.children_user + after.children_system - before.children_user - before.children_system

    assert any(work() < 3 for _ in range(3))
