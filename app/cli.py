"""The `podium` command.

Run without arguments it starts Podium and opens the browser. When this install is already
running, it only opens the browser.
"""

import argparse
import hmac
import logging
import logging.handlers
import secrets
import socket
import sys
import threading
import time
import webbrowser

import httpx2

from app import paths
from app.api.session import health_proof
from app.auth import new_launch_code
from app.config import settings
from app.guard import LOOPBACK

logger = logging.getLogger("podium")


def main(arguments: list[str] | None = None) -> int:
    options = _parser().parse_args(arguments)
    if options.command == "where":
        print(paths.data_dir())
        return 0
    running = running_port(options.port)
    if options.command == "open" and running is None:
        print("Podium is not running. Start it with: podium", file=sys.stderr)
        return 1
    if running is not None:
        show(running, options.browser)
        return 0
    return start(options.host, options.port, options.browser)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="podium", description="Your own chat app for any model.")
    parser.add_argument("--port", type=int, default=settings.podium_port, help="default: %(default)s")
    parser.add_argument("--host", default=settings.podium_host, help="another address needs PODIUM_PASSWORD")
    parser.add_argument("--no-browser", dest="browser", action="store_false", help="print the link instead")
    commands = parser.add_subparsers(dest="command", metavar="command")
    commands.add_parser("start", help="start Podium and open the browser (the default)")
    commands.add_parser("open", help="open the browser and sign it in to the Podium that is running")
    commands.add_parser("where", help="print the folder with your chats, files and keys")
    return parser


def start(host: str, port: int, browser: bool) -> int:
    if settings.hosted:
        print("PODIUM_MODE=hosted runs with: uvicorn app.main:create_app --factory", file=sys.stderr)
        return 1
    if host not in LOOPBACK and not settings.podium_password:
        print(f"Other computers can reach {host}. Set PODIUM_PASSWORD first.", file=sys.stderr)
        return 1
    chosen = port if is_free(host, port) else free_port(host)
    if chosen != port:
        print(f"Port {port} is taken by another program, so Podium uses {chosen}.")
    log_to_file()

    import uvicorn

    from app.main import create_app

    record = paths.data_dir() / "port"
    server = uvicorn.Server(
        uvicorn.Config(create_app(chosen), host=host, port=chosen, log_config=None, access_log=False)
    )
    threading.Thread(target=_show_when_ready, args=(server, chosen, browser), daemon=True).start()
    paths.private_file(record).write_text(str(chosen))
    try:
        server.run()
    finally:
        record.unlink(missing_ok=True)
    return 0 if server.started else 1


def _show_when_ready(server, port: int, browser: bool) -> None:
    while not server.started:
        if server.should_exit:
            return
        time.sleep(0.02)
    show(port, browser)


def show(port: int, browser: bool) -> None:
    link = f"http://127.0.0.1:{port}/#code={new_launch_code()}"
    print(f"Podium is running at http://127.0.0.1:{port}")
    if not (browser and webbrowser.open(link)):
        print(f"Open this link within five minutes to sign in: {link}")


def running_port(preferred: int) -> int | None:
    """Where this install already runs, if it does."""
    record = paths.data_dir() / "port"
    recorded = record.read_text().strip() if record.exists() else ""
    candidates = dict.fromkeys([int(recorded)] if recorded.isdigit() else []) | {preferred: None}
    return next((port for port in candidates if _is_ours(port)), None)


def _is_ours(port: int) -> bool:
    """Another program on the port must never receive a launch code, so it has to prove itself first."""
    nonce = secrets.token_urlsafe(16)
    try:
        answer = httpx2.get(f"http://127.0.0.1:{port}/api/health", params={"nonce": nonce}, timeout=1, trust_env=False)
        proof = str(answer.json()["proof"])
    except (httpx2.HTTPError, ValueError, KeyError, TypeError):
        return False
    return hmac.compare_digest(proof.encode(), health_proof(nonce, port).encode())


def is_free(host: str, port: int) -> bool:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if sys.platform != "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host.strip("[]"), port))
        except OSError:
            return False
    return True


def free_port(host: str) -> int:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.bind((host.strip("[]"), 0))
        return probe.getsockname()[1]


def log_to_file() -> None:
    folder = paths.private_dir(paths.data_dir() / "logs")
    file = logging.handlers.RotatingFileHandler(
        paths.private_file(folder / "podium.log"), maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s", handlers=[file])


if __name__ == "__main__":
    sys.exit(main())
