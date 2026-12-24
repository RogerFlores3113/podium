"""`podium mcp` as a real program, started and stopped the way other apps do it."""

import asyncio
import json
import os
import signal
import subprocess
import threading
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import pytest
from mcp import Client, StdioServerParameters, stdio_client
from sqlalchemy import text

from app.db import Database
from app.models import Message
from app.schema import prepare
from app.services import memories
from tests.mcp.server_helpers import APP, program, switch, write_chat

LIST_TOOLS = {
    "jsonrpc": "2.0",
    "method": "tools/list",
    "params": {
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientInfo": {"name": "by-hand", "version": "1"},
            "io.modelcontextprotocol/clientCapabilities": {},
        }
    },
}


@asynccontextmanager
async def connected(started: StdioServerParameters, mode="auto"):
    """An app that starts the program and talks to it."""
    async with Client(stdio_client(started), mode=mode, client_info=APP) as client:
        yield client


@contextmanager
def by_hand(started: StdioServerParameters, **env):
    """The bare program, to see every byte it writes and how it ends."""
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "text": True}
    process = subprocess.Popen([started.command, *started.args], env=os.environ | started.env | env, **pipes)
    limit = threading.Timer(15, process.kill)  # so that a test which waits for its next line fails instead
    limit.start()
    try:
        yield process
    finally:
        limit.cancel()
        process.kill()
        process.communicate()


def ask(process: subprocess.Popen, id: int) -> dict:
    """The next line on stdout, after a request for the list of tools."""
    process.stdin.write(json.dumps(LIST_TOOLS | {"id": id}) + "\n")
    process.stdin.flush()
    return json.loads(process.stdout.readline())


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_an_app_that_starts_the_program_finds_and_reads_chats_while_the_address_is_off(runtime, mode):
    chat = await write_chat(runtime, "My sourdough smells of acetone", "It is hungry. Feed it.", title="Starter")
    await switch(runtime, on=False)
    async with connected(program(runtime), mode) as app:
        assert app.server_info.title == "Podium"
        assert (app.protocol_version == "2026-07-28") == (mode == "auto")
        [found] = (await app.call_tool("search_chats", {"query": "hungry"})).structured_content["chats"]
        assert found["chat_id"] == str(chat.id)
        read = await app.call_tool("read_chat", {"chat_id": found["chat_id"]})
        assert [message["text"] for message in read.structured_content["messages"]] == [
            "My sourdough smells of acetone",
            "It is hungry. Feed it.",
        ]


async def test_the_switches_count_here_too_and_at_once(runtime):
    await switch(runtime, tools=["read_chat"])
    async with connected(program(runtime)) as app:
        assert [tool.name for tool in (await app.list_tools()).tools] == ["read_chat"]
        assert (await app.call_tool("search_chats", {"query": "bread"})).is_error
        await switch(runtime, tools=["search_chats"])
        assert not (await app.call_tool("search_chats", {"query": "bread"})).is_error


async def test_a_memory_carries_the_name_the_app_gives_itself(runtime):
    async with connected(program(runtime)) as app:
        assert not (await app.call_tool("save_memory", {"text": "Bakes on Sundays"})).is_error
    async with runtime.db.read() as session:
        [memory] = await memories.listed(session, "local")
    assert memories.origin_of(memory) == "Test app"


async def test_a_reply_that_podium_is_writing_goes_on(runtime):
    chat = await write_chat(runtime, "question")
    async with runtime.db.write() as session:
        reply = Message(conversation_id=chat.id, parent_id=chat.leaf_id, user_id="local", role="assistant")
        reply.status = "running"
        session.add(reply)
    async with connected(program(runtime)) as app:
        assert not (await app.call_tool("list_models")).is_error
    async with runtime.db.read() as session:
        assert (await session.get(Message, reply.seq)).status == "running"


def test_only_the_protocol_reaches_stdout_and_the_program_ends_with_its_input(alone):
    with by_hand(alone) as process:
        assert len(ask(process, 1)["result"]["tools"]) == 6
        process.stdin.write("this is not the protocol\n")
        assert ask(process, 2)["id"] == 2
        rest, complaints = process.communicate(timeout=5)  # closes the input
        assert (process.returncode, rest) == (0, "")
        assert "Traceback" not in complaints


@pytest.fixture
def alone(tmp_path):
    """The program on a data folder that no Podium has used yet."""
    folder = tmp_path / "new"
    database = SimpleNamespace(url=f"sqlite+aiosqlite:///{folder / 'podium.db'}")
    return program(SimpleNamespace(data_dir=folder, db=database))


async def test_it_works_before_podium_was_ever_started(alone, tmp_path):
    async with connected(alone) as app:
        assert (await app.call_tool("search_chats")).structured_content == {"chats": []}
    assert (tmp_path / "new" / "podium.db").exists()


def test_hosted_podium_has_no_program(alone):
    with by_hand(alone, PODIUM_MODE="hosted") as process:
        said, complaint = process.communicate(timeout=10)
    assert (process.returncode, said) == (1, "")
    assert "on your own computer" in complaint


async def test_data_of_a_newer_podium_is_left_alone(tmp_path, alone):
    (tmp_path / "new").mkdir()
    database = Database(alone.env["PODIUM_DATABASE_URL"])
    await prepare(database)
    async with database.write() as session:
        await session.execute(text("UPDATE alembic_version SET version_num = 'from-the-future'"))
    await database.close()
    with by_hand(alone) as process:
        said, complaint = await asyncio.to_thread(process.communicate, timeout=10)
    assert (process.returncode, said) == (1, "")
    assert complaint.strip().endswith("Update Podium to open it.") and "Traceback" not in complaint


def test_ctrl_c_ends_it_while_it_waits_for_input(alone):
    with by_hand(alone) as process:
        ask(process, 1)
        process.send_signal(signal.SIGINT)
        assert process.wait(timeout=10) != 0
        assert "Traceback" not in process.stderr.read()
