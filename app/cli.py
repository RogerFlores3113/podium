"""The `podium` command.

Run without arguments it starts Podium and opens the browser. When this install is already
running, it only opens the browser.
"""

import argparse
import logging
import logging.handlers
import os
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from filelock import Timeout

from app import paths
from app.config import settings
from app.launch import is_ours, new_launch_code

logger = logging.getLogger("podium")

LOOPBACK = {"127.0.0.1", "localhost", "::1", "[::1]"}
LAST_PORT = 65535
START_SECONDS = 15  # how long another start may take before this one gives up on it
STOP_SECONDS = 3  # for what is still being sent when Podium ends


def main(arguments: list[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    if options.command == "where":
        print(paths.data_dir())
        return 0
    if options.command == "mcp":
        if not _may_open_data():
            return 1
        from app.mcp import stdio

        return stdio.run()
    if options.command in ("backup", "restore"):
        return _in_words(back_up if options.command == "backup" else restore, options)
    running = running_port(options.port)
    if running is None and options.command == "open":
        print("Podium is not running. Start it with: podium", file=sys.stderr)
        return 1
    if running is None:
        try:
            with paths.folder_lock().acquire(blocking=False):
                return start(options.host, options.port, options.browser)
        except Timeout:
            running = _wait_for_the_other(options.port)
    if running is None:
        print("Another Podium uses this data but does not answer. Stop it, then try again.", file=sys.stderr)
        return 1
    show(running, options.browser)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="podium", description="Your own chat app for any model.")
    parser.add_argument("--port", type=_port, default=settings.podium_port, help="default: %(default)s")
    parser.add_argument("--host", default=settings.podium_host, help="another address needs PODIUM_PASSWORD")
    parser.add_argument("--no-browser", dest="browser", action="store_false", help="print the link instead")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.add_parser("start", help="start Podium and open the browser (the default)")
    commands.add_parser("open", help="open the browser and sign it in to the Podium that is running")
    commands.add_parser("where", help="print the folder with your chats, files and keys")
    saving = commands.add_parser("backup", help="save your chats, files and settings in one file")
    saving.add_argument("file", nargs="?", type=Path, default=Path(), help="default: a new file in this folder")
    saving.add_argument("--with-key", action="store_true", help="also save the key that opens your saved API keys")
    restoring = commands.add_parser("restore", help="go back to a backup, while Podium is closed")
    restoring.add_argument("file", type=Path)
    commands.add_parser("mcp", help="for other apps that use your Podium: they start this by themselves")
    return parser


def _port(typed: str) -> int:
    if not typed.isdecimal() or int(typed) > LAST_PORT:
        raise argparse.ArgumentTypeError(f"{typed} is no port. Choose a number up to {LAST_PORT}.")
    return int(typed)


# ---- starting ----


def start(host: str, port: int, browser: bool) -> int:
    if settings.hosted:
        print("PODIUM_MODE=hosted runs with: uvicorn app.main:create_app --factory", file=sys.stderr)
        return 1
    if host not in LOOPBACK and not settings.podium_password:
        print(f"Other computers can reach {host}. Set PODIUM_PASSWORD first.", file=sys.stderr)
        return 1
    if not _finish_restore():
        return 1
    try:
        listening = listen(host, port)
    except OSError as error:
        print(f"Podium cannot listen on {host}: {error.strerror or error}.", file=sys.stderr)
        return 1
    chosen = listening.getsockname()[1]
    if chosen != port:
        print(f"Port {port} is taken by another program, so Podium uses {chosen}.")
    log_to_file()
    if has_wal_fault():
        logger.warning("SQLite %s has a rare fault. Install Podium with uv's own Python.", sqlite3.sqlite_version)
    server = _server(chosen)
    threading.Thread(target=_show_when_ready, args=(server, chosen, browser), daemon=True).start()
    record = paths.private_file(paths.data_dir() / "port")
    record.write_text(str(chosen))
    try:
        with suppress(KeyboardInterrupt):  # uvicorn passes Ctrl+C on once it has ended everything
            server.run(sockets=[listening])
    finally:
        record.unlink(missing_ok=True)
    return 0 if server.started else 1


def _server(port: int):
    import uvicorn

    from app.main import create_app

    app = create_app(port)

    class Server(uvicorn.Server):
        async def shutdown(self, sockets=None):
            # It waits until every open request is over, and a reply can take many minutes.
            await app.state.runtime.runs.close()
            await super().shutdown(sockets)

    config = uvicorn.Config(app, log_config=None, access_log=False, timeout_graceful_shutdown=STOP_SECONDS)
    return Server(config)


def listen(host: str, port: int) -> socket.socket:
    """Takes the port at once, so nobody can come in between. The next ones follow if it is not free.

    The search is in order because browsers keep what they stored by address and port.
    """
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    for candidate in (*range(port, min(port + 10, LAST_PORT + 1)), 0):
        listening = socket.socket(family, socket.SOCK_STREAM)
        # On Windows the usual option would let two programs share a port, and this one forbids it.
        option = socket.SO_EXCLUSIVEADDRUSE if sys.platform == "win32" else socket.SO_REUSEADDR
        listening.setsockopt(socket.SOL_SOCKET, option, 1)
        try:
            listening.bind((host.strip("[]"), candidate))
            listening.listen(128)
            return listening
        except OSError:
            listening.close()
            if candidate == 0:
                raise
    raise AssertionError("unreachable")


def has_wal_fault(version: tuple[int, ...] = sqlite3.sqlite_version_info) -> bool:
    """Before 3.51.3 two programs writing at the same instant could damage the database, however rarely.

    Podium writes from one place, but `podium mcp` is a second program. See https://sqlite.org/wal.html.
    """
    repaired = version >= (3, 51, 3) or (3, 50, 7) <= version < (3, 51) or (3, 44, 6) <= version < (3, 45)
    return not repaired


def log_to_file() -> None:
    folder = paths.private_dir(paths.data_dir() / "logs")
    file = logging.handlers.RotatingFileHandler(
        paths.private_file(folder / "podium.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[file])


# ---- backups ----


def _in_words(work: Callable[[argparse.Namespace], None], options: argparse.Namespace) -> int:
    """Does the work, or says why not."""
    from app.services.backup import BackupProblem

    if settings.hosted or settings.podium_database_url:
        print("This Podium keeps its data in another database. Back it up with the tools of that.", file=sys.stderr)
        return 1
    try:
        work(options)
    except BackupProblem as problem:
        print(problem, file=sys.stderr)
    except OSError as error:
        print(f"That did not work: {error.strerror or error}. Nothing was changed.", file=sys.stderr)
    except KeyboardInterrupt:
        print("Stopped before it was done.", file=sys.stderr)
    else:
        return 0
    return 1


def back_up(options: argparse.Namespace) -> None:
    from app.services import backup

    saved = backup.save(paths.data_dir(), options.file.expanduser().absolute(), options.with_key)
    print(f"Your backup is {saved}")
    if options.with_key:
        print("Anyone who has this file can read your chats and use your API keys. Keep it in a safe place.")
    else:
        print("Your saved keys are not in it. On another computer you enter them again after a restore.")
        print("To put them in, make the backup with: podium backup --with-key")


def restore(options: argparse.Namespace) -> None:
    from app.services import backup

    before = backup.restore(paths.data_dir(), options.file.expanduser().absolute())
    print("Your backup is restored. Start Podium with: podium")
    if before:
        print(f"What was here before is in {before}")


def _finish_restore() -> bool:
    """Before anything opens the data: a restore that was killed can have left it without a database."""
    from app.services import backup

    try:
        was_cut_off = backup.finish_restore(paths.data_dir())
    except OSError as error:
        print(f"A restore was cut off and cannot go on: {error.strerror or error}.", file=sys.stderr)
        print("Close other programs that use Podium's data, then start Podium again.", file=sys.stderr)
        return False
    if was_cut_off:
        folder = paths.data_dir() / "backups"
        print(f"A restore had been cut off. It is done now. What was here before is in {folder}", file=sys.stderr)
    return True


def _may_open_data() -> bool:
    """For `podium mcp`, which works beside a running Podium and holds no lock."""
    from app.services import backup

    if not (paths.data_dir() / backup.RESTORING).exists():
        return True
    try:
        with paths.folder_lock().acquire(blocking=False):
            return _finish_restore()
    except Timeout:
        print("A backup is being restored. Try again in a moment.", file=sys.stderr)
        return False


# ---- the browser ----


def _show_when_ready(server, port: int, browser: bool) -> None:
    while not server.started:
        if server.should_exit:
            return
        time.sleep(0.02)
    show(port, browser)


def show(port: int, browser: bool) -> None:
    """Printed without waiting for a full buffer: the output may go to a file that somebody reads."""
    address = f"http://127.0.0.1:{port}"
    link = f"{address}/#code={new_launch_code()}"
    print(f"Podium is running at {address}", flush=True)
    if browser and can_open_browser() and webbrowser.open(link):
        return
    print(f"Open this link within five minutes to sign in: {link}", flush=True)
    if os.environ.get("SSH_CONNECTION"):
        print(f"From your own computer, first run: ssh -L {port}:127.0.0.1:{port} <this machine>", flush=True)


def can_open_browser() -> bool:
    """Not where Python would start a text browser that takes over the terminal."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("CI"):
        return False
    has_screen = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    return bool(has_screen) or not sys.platform.startswith("linux")


# ---- finding the one that runs ----


def running_port(preferred: int) -> int | None:
    """Where this install already runs, if it does."""
    record = paths.data_dir() / "port"
    recorded = record.read_text().strip() if record.exists() else ""
    candidates = dict.fromkeys([int(recorded)] if recorded.isdigit() else []) | {preferred: None}
    return next((port for port in candidates if is_ours(port)), None)


def _wait_for_the_other(preferred: int) -> int | None:
    limit = time.monotonic() + START_SECONDS
    while time.monotonic() < limit:
        if port := running_port(preferred):
            return port
        time.sleep(0.1)
    return None


if __name__ == "__main__":
    sys.exit(main())
