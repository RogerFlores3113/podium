"""Starting the test servers, and waiting for what they cause."""

import asyncio
import json
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn

HERE = Path(__file__).parent


def plain(**wishes) -> dict:
    """The command that starts the plain server. plain.py says what it can be asked for."""
    wishes = {name: str(wish) if isinstance(wish, Path) else wish for name, wish in wishes.items()}
    return {"command": sys.executable, "args": ["-I", "-S", str(HERE / "plain.py"), json.dumps(wishes)]}


def kitchen() -> dict:
    """The command that starts the server made with the official library."""
    return {"command": sys.executable, "args": ["-I", str(HERE / "kitchen.py")]}


@asynccontextmanager
async def serving(app, port: int = 0) -> AsyncIterator[str]:
    """Runs a web app on this computer, and gives its address without a slash at the end."""
    with socket.create_server(("127.0.0.1", port)) as listener:
        config = uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=1, ws="none", lifespan="on")
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        await until(lambda: server.started)
        try:
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


async def until(condition: Callable[[], object], seconds: float = 8) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.002)


def lines(journal: Path) -> list[str]:
    return journal.read_text().splitlines() if journal.exists() else []


def pids(journal: Path, what: str = "started") -> list[int]:
    """The programs in the journal of a plain server: those `started`, or each `child`."""
    return [int(line.split()[1]) for line in lines(journal) if line.startswith(what)]


def is_running(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")
