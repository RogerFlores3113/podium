"""Hosted Podium for tests in a browser: its database is empty, and its model only pretends.

    python -m tests.fakes.hosted --port 7700 --provider http://127.0.0.1:8199

`PODIUM_TEST_POSTGRES` names the server on which the database is made, and removed at the end.
"""

import argparse
import asyncio
import os
import signal
import sys
from dataclasses import replace

import httpx2
import uvicorn

from app import runtime
from app.config import settings
from app.main import create_app
from app.providers.presets import PRESETS
from tests.conftest import empty_postgres

REPLIES = 2  # that a guest can ask for


async def serve(port: int, provider: str) -> None:
    async with empty_postgres() as address:
        settings.podium_mode = "hosted"
        settings.podium_database_url = address
        settings.podium_secret_key = settings.guest_jwt_secret = "only-for-tests-in-a-browser-00000000"
        settings.openai_api_key = os.environ["OPENAI_API_KEY"] = "pretend"
        settings.guest_max_messages_per_session = REPLIES
        PRESETS["openai"] = replace(PRESETS["openai"], protocol="openai-chat", base_url=f"{provider}/v1")
        runtime.public_client = httpx2.AsyncClient  # the pretend provider is on this computer, not on the internet
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # uvicorn passes it on when it is done
        about = uvicorn.Config(create_app(port), host="127.0.0.1", port=port, log_level="warning")
        await uvicorn.Server(about).serve()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--provider", required=True)
    given = parser.parse_args()
    asyncio.run(serve(given.port, given.provider))
