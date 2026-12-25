"""`podium mcp`: the tools for other apps, for apps that start a program instead of calling an address.

Whoever can start this program can also read the data folder, so it asks for no token. Podium may be running
at the same time or not. Only the protocol may reach stdout: the other app gives up at the first stray line.
"""

import asyncio
import logging
import signal
import sys

from app.auth import Identity, ensure_user
from app.config import settings
from app.mcp.server import serve_stdio
from app.models import LOCAL_USER
from app.runtime import Runtime
from app.schema import NewerDatabase, OtherDatabase, prepare


def run() -> int:
    """Works until the other app closes the connection. What prevents that is said on stderr."""
    if settings.hosted:
        print("podium mcp works with a Podium on your own computer. Use the address of this one.", file=sys.stderr)
        return 1
    logging.basicConfig(level=logging.WARNING)  # to stderr, which other apps keep as a log
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # Python would wait for the thread that reads the input
    try:
        asyncio.run(_serve())
    except (NewerDatabase, OtherDatabase) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


async def _serve() -> None:
    # Not Runtime.running(): it marks every reply that is being written as broken off, and Podium may be writing one.
    runtime = Runtime(settings.podium_port)
    try:
        await prepare(runtime.db)
        await ensure_user(runtime.db, Identity(LOCAL_USER))
        await serve_stdio(runtime)
    finally:
        await runtime.jobs.close()
        await runtime.http.aclose()
        await runtime.web.aclose()
        await runtime.db.close()
