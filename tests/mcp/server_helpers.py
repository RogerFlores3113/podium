"""Podium on a real port, apps that connect to it, and chats for them to find."""

import asyncio
import sys
from contextlib import asynccontextmanager

import httpx2
import uvicorn
from mcp import Client, StdioServerParameters
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Implementation

from app.db import new_id
from app.main import create_app
from app.mcp import tokens
from app.models import Conversation, Message
from app.services import user_settings

APP = Implementation(name="test-app", title="Test app", version="1")


@asynccontextmanager
async def served(runtime):
    """The address of a web server in this event loop, with the real app around the test's runtime."""
    podium = create_app(runtime.port)
    podium.state.runtime = runtime
    web = uvicorn.Server(uvicorn.Config(podium, port=0, lifespan="off", log_config=None, access_log=False))
    serving = asyncio.create_task(web.serve())
    while not web.started:
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{web.servers[0].sockets[0].getsockname()[1]}"
    finally:
        web.should_exit = True
        await serving


@asynccontextmanager
async def connect(address, token, mode="auto"):
    """An app that knows the address and a token. "legacy" is one from before the protocol of 2026-07-28."""
    headers = {"Authorization": f"Bearer {token}"}
    async with (
        httpx2.AsyncClient(headers=headers, timeout=30, trust_env=False) as http,
        Client(streamable_http_client(f"{address}/mcp", http_client=http), mode=mode, client_info=APP) as client,
    ):
        yield client


def program(runtime) -> StdioServerParameters:
    """`podium mcp`, on the data of this runtime."""
    env = {"PODIUM_DATA_DIR": str(runtime.data_dir), "PODIUM_DATABASE_URL": runtime.db.url, "PODIUM_MODE": "local"}
    return StdioServerParameters(command=sys.executable, args=["-m", "app.cli", "mcp"], env=env)


async def switch(runtime, *, on=True, tools=None, user="local"):
    """What the person shares. No tools: what is shared before anybody changes it."""
    async with runtime.db.write() as session:
        await user_settings.change(session, user, {"share": {"on": on, "tools": tools}})


async def let_in(runtime, *, on=True, tools=None, user="local", name="Claude") -> str:
    """Switches sharing on, and makes a token for one app."""
    await switch(runtime, on=on, tools=tools, user=user)
    async with runtime.db.write() as session:
        return (await tokens.create(session, user, name))[1]


async def write_chat(runtime, *texts, user="local", title=None, **chat) -> Conversation:
    """A chat with these texts, question and answer in turn."""
    async with runtime.db.write() as session:
        row = Conversation(user_id=user, title=title, **chat)
        session.add(row)
        await session.flush()
        for index, text in enumerate(texts):
            message = Message(
                id=new_id(),
                conversation_id=row.id,
                parent_id=row.leaf_id,
                user_id=user,
                role="assistant" if index % 2 else "user",
                parts=[{"type": "text", "text": text}],
                content=text,
            )
            session.add(message)
            await session.flush()
            row.leaf_id = message.id
    return row
