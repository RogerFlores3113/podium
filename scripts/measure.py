"""How much time Podium itself takes, and how much memory. It needs about a minute and no key.

    uv run python -m scripts.measure

A provider that only pretends answers at once, so what is left is Podium's own time. Podium runs in a process of its
own with an empty data folder, the way `podium` starts it. The goals are those of docs/plans/podium-harness.md.
"""

import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from queue import Queue
from threading import Thread

import httpx2

from app.cli import listen

WARM_UP, SENDS, STOPS = 5, 60, 20
IDLE_SECONDS = 30


@dataclass(frozen=True, slots=True)
class Sent:
    """Seconds since the epoch. All processes share the clock of this computer."""

    began: float
    first_text: float
    last_text: float
    ended: float


@dataclass(frozen=True, slots=True)
class Line:
    what: str
    values: list[float]
    goal: float
    unit: str = "ms"


def table(lines: Iterable[Line]) -> str:
    rows = ["| | Median | 95 % below | Goal |", "|---|---|---|---|"]
    for line in lines:
        median, high = statistics.median(line.values), percentile(line.values, 95)
        limit = f"{line.goal:g} {line.unit}"
        rows.append(f"| {line.what} | {median:.1f} {line.unit} | {high:.1f} {line.unit} | {limit} |")
    return "\n".join(rows)


def percentile(values: list[float], percent: float) -> float:
    """The smallest value that so many of them do not exceed."""
    ordered = sorted(values)
    return ordered[max(0, -int(-len(ordered) * percent // 100) - 1)]


def frames(lines: Iterable[str]) -> Iterator[dict]:
    for line in lines:
        if line.startswith("data: "):
            yield json.loads(line[6:])


def has_text(frame: dict) -> bool:
    """Whether a reader sees a word of the reply because of this frame."""
    if frame["type"] == "text":
        return bool(frame["text"])
    return frame["type"] == "part" and frame["part"]["type"] == "text" and bool(frame["part"]["text"])


class Podium:
    """A running Podium, and somebody who is signed in to it."""

    def __init__(self, port: int, link: str):
        self.http = httpx2.Client(base_url=f"http://127.0.0.1:{port}/api", timeout=30, trust_env=False)
        code = link.partition("#code=")[2]
        token = self.http.post("/session", json={"code": code}).raise_for_status().json()["token"]
        self.http.headers["Authorization"] = f"Bearer {token}"

    def connect(self, address: str) -> str:
        wanted = {"preset": "custom", "name": "Playground", "base_url": f"{address}/v1"}
        return self.http.post("/connections", json=wanted).raise_for_status().json()["id"]

    @contextmanager
    def reply(self, connection: str, model: str, words: str, chat: str, parent: str | None) -> Iterator["Reply"]:
        ids = {"message": str(uuid.uuid4()), "reply": str(uuid.uuid4())}
        body = {
            "chat_id": chat,
            "parent_id": parent,
            "message": {"id": ids["message"], "parts": [{"type": "text", "text": words}]},
            "replies": [{"id": ids["reply"], "model": {"connection_id": connection, "model_id": model}}],
        }
        began = time.time()
        with self.http.stream("POST", "/runs", json=body) as response:
            if response.status_code != 200:
                raise SystemExit(f"Podium answered {response.status_code}: {response.read().decode()}")
            yield Reply(ids["reply"], began, frames(response.iter_lines()))


@dataclass(frozen=True, slots=True)
class Reply:
    id: str
    began: float
    frames: Iterator[dict]

    def until_text(self) -> tuple[str, float]:
        """The run, and when the first word came."""
        run = ""
        for frame in self.frames:
            run = frame.get("run_id", run)
            if has_text(frame):
                return run, time.time()
        raise SystemExit("The reply had no text.")

    def finish(self) -> Sent:
        _run, first = self.until_text()
        last = first
        for frame in self.frames:
            if has_text(frame):
                last = time.time()
        return Sent(self.began, first, last, time.time())


# ---- processes ----


def free_port() -> int:
    with listen("127.0.0.1", 0) as taken:
        return taken.getsockname()[1]


@contextmanager
def process(module: str, *arguments: str, **environment: str) -> Iterator[subprocess.Popen]:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("PODIUM_")}
    command = [sys.executable, "-u", "-m", module, *arguments]
    started = subprocess.Popen(command, env=clean | environment, stdout=subprocess.PIPE, text=True)
    try:
        yield started
    finally:
        started.terminate()
        started.wait()


@contextmanager
def playground(delay: int) -> Iterator[str]:
    port = free_port()
    address = f"http://127.0.0.1:{port}"
    with process("tests.fakes.playground", "--port", str(port), "--delay", str(delay)):
        until_it_answers(f"{address}/v1/models")
        yield address


@contextmanager
def podium(folder: str) -> Iterator[tuple[Podium, float, int]]:
    """A running one, the milliseconds until it answered, and its process."""
    port, began = free_port(), time.perf_counter()
    arguments = ("--no-browser", "--port", str(port))
    with process("app.cli", *arguments, PODIUM_DATA_DIR=folder) as started:
        until_it_answers(f"http://127.0.0.1:{port}/api/health")
        milliseconds = (time.perf_counter() - began) * 1000
        yield Podium(port, _link(started)), milliseconds, started.pid


def until_it_answers(address: str) -> None:
    limit = time.monotonic() + 30
    while time.monotonic() < limit:
        try:
            httpx2.get(address, trust_env=False).raise_for_status()
            return
        except httpx2.HTTPError:
            time.sleep(0.005)
    raise SystemExit(f"Nothing answered at {address}.")


def _link(started: subprocess.Popen) -> str:
    found: Queue[str] = Queue()

    def read() -> None:  # goes on to the end, or the process would wait for somebody to read
        for line in started.stdout:
            if match := re.search(r"http://\S+#code=\S+", line):
                found.put(match[0])

    Thread(target=read, daemon=True).start()
    return found.get(timeout=30)


def memory(pid: int) -> float:
    """Megabytes that are really in use. `ps` counts in kilobytes on Linux and macOS."""
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)])) / 1000


# ---- measuring ----


def sends(app: Podium, provider: str) -> list[Line]:
    """One chat that grows, as in the measurement before the rebuild."""
    connection, chat, parent = app.connect(provider), str(uuid.uuid4()), None
    ahead, after, over = [], [], []
    for _ in range(WARM_UP + SENDS):
        with app.reply(connection, "writer-1", "hello there", chat, parent) as reply:
            sent = reply.finish()
        parent = reply.id
        # After its first reply Podium also asks for the name of the chat, so the newest is not always ours.
        asked = next(one for one in _requests(provider)["seen"] if one["at"] > sent.began)
        ahead.append((asked["at"] - sent.began) * 1000)
        after.append((sent.first_text - asked["answered"]) * 1000)
        over.append((sent.ended - sent.last_text) * 1000)
    ahead, after, over = ahead[WARM_UP:], after[WARM_UP:], over[WARM_UP:]
    return [
        Line("Until the provider gets the request", ahead, goal=15),
        Line("From the provider's first word to yours", after, goal=5),
        Line("From the last word until you can go on", over, goal=50),
    ]


def stops(app: Podium, provider: str) -> Line:
    connection = app.connect(provider)
    took = []
    for _ in range(STOPS):
        with app.reply(connection, "writer-1", "hello there", str(uuid.uuid4()), None) as reply:
            run, _first = reply.until_text()
            before, asked = len(_requests(provider)["left"]), time.time()
            app.http.post(f"/runs/{run}/stop").raise_for_status()
            for _frame in reply.frames:
                pass
        while len(left := _requests(provider)["left"]) == before:
            time.sleep(0.005)
        took.append((left[-1] - asked) * 1000)
    return Line("Until a stop reaches the provider", took, goal=100)


def _requests(provider: str) -> dict:
    return httpx2.get(f"{provider}/requests?last=3", trust_env=False).json()


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="podium-measure-") as folder:
        with podium(folder) as (_app, first_start, _pid):
            pass
        with playground(0) as quick, playground(4) as steady, podium(folder) as (app, start, pid):
            time.sleep(IDLE_SECONDS)
            idle = memory(pid)
            lines = [
                Line("First start until it answers", [first_start], goal=1000),
                Line("Later starts", [start], goal=1000),
                Line("Memory after 30 quiet seconds", [idle], goal=120, unit="MB"),
                *sends(app, quick),
                stops(app, steady),
            ]
            print(table(lines))
            print(f"\nMemory after {WARM_UP + SENDS + STOPS} replies: {memory(pid):.0f} MB")


if __name__ == "__main__":
    main()
