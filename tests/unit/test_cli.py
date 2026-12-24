"""Starting Podium for real, as its own process."""

import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx2
import pytest

from app import cli
from app.config import settings


def free_port() -> int:
    return cli.free_port("127.0.0.1")


class Started:
    def __init__(self, data_dir, *arguments, **environment):
        self.process = subprocess.Popen(
            [sys.executable, "-m", "app.cli", "--no-browser", *arguments],
            env=os.environ | {"PODIUM_DATA_DIR": str(data_dir), "PYTHONUNBUFFERED": "1", **environment},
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
    podium.stop()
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


def test_hosted_mode_is_not_started_by_the_command(monkeypatch, capsys):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    assert cli.start("127.0.0.1", free_port(), browser=False) == 1
    assert "uvicorn" in capsys.readouterr().err


def test_a_taken_port_is_not_free():
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        assert not cli.is_free("127.0.0.1", taken.getsockname()[1])
    assert cli.is_free("127.0.0.1", free_port())


def test_podium_is_ready_within_two_seconds(start):
    """The goal is one second on a laptop. The limit leaves room for a busy test machine."""
    began = time.perf_counter()
    start("--port", str(free_port())).read_link()
    assert time.perf_counter() - began < 2
