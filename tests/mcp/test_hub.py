"""Connections to tool servers: kept open, brought back, and never in anybody's way."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time

import httpx2
import pytest
from sqlalchemy import update
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, Response, StreamingResponse
from starlette.routing import Route

from app.auth import Identity
from app.config import settings
from app.errors import Problem
from app.mcp import connection, hub, tools
from app.mcp.connection import Connection, Spec
from app.mcp.hub import Hub
from app.models import McpServer
from app.tools.base import ToolFailed
from tests.mcp.servers.helpers import is_running, kitchen, lines, pids, plain, serving, until
from tests.mcp.servers.kitchen import build

ECHO = {"name": "echo", "inputSchema": {"type": "object"}}


@pytest.fixture
async def connect(quick):
    """Opens connections, and closes them after the test."""
    opened = []

    def connect(*specs: dict, **spec) -> Connection:
        """With several `specs`, each attempt gets the next one, and the last one is used again and again."""
        waiting = list(specs or [spec])

        async def prepare() -> Spec | None:
            now = waiting.pop(0) if len(waiting) > 1 else waiting[0]
            if isinstance(now, Exception):
                raise now
            return Spec(**now) if now else None

        one = Connection("Test", prepare, changed=lambda _: None)
        opened.append(one)
        one.start()
        return one

    yield connect
    await asyncio.gather(*(one.stop() for one in opened))


async def text_of(one: Connection, tool: str, progress=lambda line: None, **arguments) -> str:
    result = await one.call(tool, arguments, progress)
    return result["content"][0]["text"]


def names(one: Connection) -> list[str]:
    return [tool["name"] for tool in one.tools]


# ---- one connection: programs ----


async def test_a_program_is_started_and_its_tools_can_be_used(connect):
    one = connect(**plain())
    assert (one.state, one.tools) == ("starting", [])
    await until(lambda: one.state == "ready")
    assert (names(one), one.title, one.version, one.protocol) == (["echo"], "plain", "1.2", "2025-06-18")
    assert json.loads(await text_of(one, "echo", a=1)) == {"a": 1}


async def test_a_missing_command_is_named_and_tried_again_with_growing_pauses(connect, monkeypatch):
    attempts = []

    def missing(*_):
        attempts.append(time.monotonic())
        raise connection.Unusable("Command not found: no-such-program.")

    monkeypatch.setattr(connection, "Program", missing)
    one = connect(command="no-such-program")
    await until(lambda: len(attempts) == 5)
    assert (one.state, one.message) == ("failed", "Command not found: no-such-program.")
    pauses = [later - earlier for earlier, later in zip(attempts, attempts[1:], strict=False)]
    assert all(pause >= 0.02 * 2**n for n, pause in enumerate(pauses))


async def test_a_program_that_dies_while_nothing_happens_comes_back(connect, journal):
    one = connect(**plain(journal=journal))
    await until(lambda: one.state == "ready")
    os.kill(pids(journal)[0], signal.SIGKILL)
    await until(lambda: len(pids(journal)) == 2 and one.state == "ready")
    assert json.loads(await text_of(one, "echo", a=1)) == {"a": 1}


async def test_a_program_that_ends_at_once_fails_with_its_last_words(connect):
    one = connect(**plain(exits=True, says="No API key"))
    await until(lambda: one.state == "failed")
    assert one.message == "The program ended right after it started."
    assert "No API key" in one.log.lines


@pytest.mark.parametrize(
    "error, message",
    [
        (connection.Unusable("Enter the key again."), "Enter the key again."),
        (RuntimeError("secret"), "This server could not be connected. The log of Podium has the details."),
    ],
)
async def test_what_cannot_even_be_prepared_fails_with_a_reason(connect, error, message):
    one = connect(error)
    await until(lambda: one.state == "failed")
    assert one.message == message


async def test_a_call_that_ends_the_connection_may_have_run_and_is_not_repeated(connect, journal):
    one = connect(**plain(journal=journal))
    await until(lambda: one.state == "ready")
    with pytest.raises(ToolFailed, match="may have run"):
        await one.call("die", {}, lambda line: None)
    await until(lambda: len(pids(journal)) == 2 and one.state == "ready")
    assert lines(journal).count("tools/call die") == 1


async def test_a_call_does_not_wait_for_the_pause_to_end(connect, journal, monkeypatch):
    monkeypatch.setattr(connection, "FIRST_PAUSE", 60)
    one = connect(**plain(journal=journal))
    await until(lambda: one.state == "ready")
    os.kill(pids(journal)[0], signal.SIGKILL)
    await until(lambda: one.state == "failed")
    assert json.loads(await text_of(one, "echo", a=1)) == {"a": 1}


async def test_a_call_to_a_server_that_does_not_work_says_why(connect):
    one = connect(command="no-such-program")
    with pytest.raises(ToolFailed, match=r"^Test does not work at the moment\. Command not found: no-such-program\.$"):
        await one.call("echo", {}, lambda line: None)


async def test_one_broken_tool_does_not_hide_the_others(connect, tmp_path):
    broken = {"name": "broken", "inputSchema": {"type": "object", "properties": {"a": {"type": "strange"}}}}
    for_panels = ECHO | {"name": "for_panels", "_meta": {"ui": {"visibility": ["app"]}}}
    no_type = {"name": "no_type", "inputSchema": {"properties": {"a": {}}}}
    listed = [no_type, {"name": "no_schema"}, broken, for_panels, ECHO]
    (tmp_path / "tools").write_text(json.dumps(listed))
    one = connect(**plain(tools=tmp_path / "tools"))
    await until(lambda: one.state == "ready")
    assert names(one) == ["no_type", "no_schema", "echo"]
    assert one.tools[0]["inputSchema"] == {"type": "object", "properties": {"a": {}}}
    assert one.message == "Left out, because their descriptions are broken: broken."


async def test_endless_descriptions_are_cut_off(connect, tmp_path, monkeypatch):
    monkeypatch.setattr(connection, "MAX_LIST", 1_000)
    many = [ECHO | {"name": f"echo_{number}", "description": "x" * 400} for number in range(10)]
    (tmp_path / "tools").write_text(json.dumps(many))
    one = connect(**plain(tools=tmp_path / "tools"))
    await until(lambda: one.state == "ready")
    assert names(one) == ["echo_0", "echo_1"]
    assert one.message == connection.TOO_MUCH


async def test_a_line_of_progress_stays_a_line(connect):
    one = connect(**plain())
    await until(lambda: one.state == "ready")
    progress = []
    with pytest.raises(ToolFailed):
        await one.call("refuse", {"message": "x" * 100_000}, progress.append)
    assert len(progress[0]) == 200


async def test_an_old_server_that_ignores_the_version_check_is_quick_the_second_time(connect, journal, monkeypatch):
    monkeypatch.setattr("mcp.client.session.DISCOVER_TIMEOUT_SECONDS", 0.2)
    one = connect(**plain(silent=True, journal=journal))
    await until(lambda: one.state == "ready")
    assert "server/discover" in lines(journal)
    journal.unlink()
    one = connect(**plain(silent=True, journal=journal), protocol=one.protocol)
    await until(lambda: one.state == "ready")
    assert "server/discover" not in lines(journal)


async def test_a_server_that_fails_is_asked_for_its_version_again(connect, journal):
    one = connect(plain(exits=True) | {"protocol": "2025-06-18"}, plain(journal=journal) | {"protocol": "2025-06-18"})
    await until(lambda: one.state == "ready")
    assert "server/discover" in lines(journal)


async def test_a_restart_uses_what_was_changed(connect, journal):
    one = connect(plain(journal=journal), kitchen(), {})
    await until(lambda: one.state == "ready")
    one.restart()
    assert (one.state, one.tools) == ("starting", [])
    await until(lambda: one.state == "ready")
    assert one.title == "Kitchen"
    assert not is_running(pids(journal)[0])
    one.restart()
    await until(lambda: one.state == "off")
    with pytest.raises(ToolFailed, match="has removed Test or turned it off"):
        await one.call("echo", {}, lambda line: None)


async def test_a_restart_does_not_wait_for_a_server_that_is_still_starting(connect, journal):
    one = connect(plain(mute=True, journal=journal), plain(journal=journal))
    await until(lambda: pids(journal))
    one.restart()
    await until(lambda: one.state == "ready")
    first, second = pids(journal)
    assert not is_running(first) and is_running(second)


async def test_no_text_of_a_server_brings_a_character_that_postgres_refuses(connect):
    one = connect(**plain(zero=True))
    await until(lambda: one.state == "ready")
    assert one.tools[0]["description"] == "Will give back what it gets"
    assert json.loads(await text_of(one, "echo", a="give")) == {"a": "give"}
    progress = []
    with pytest.raises(ToolFailed, match=r"^Test refused the call: I give up$"):
        await one.call("refuse", {"message": "I give all"}, progress.append)
    assert progress == ["I give all"]


async def test_new_tools_are_noticed(connect, tmp_path):
    (tmp_path / "tools").write_text(json.dumps([ECHO]))
    one = connect(**plain(tools=tmp_path / "tools"))
    await until(lambda: one.state == "ready")
    (tmp_path / "tools").write_text(json.dumps([ECHO, ECHO | {"name": "new"}]))
    await one.call("change", {}, lambda line: None)
    await until(lambda: names(one) == ["echo", "new"])


async def test_a_call_that_stays_silent_is_given_up(connect, journal, monkeypatch):
    monkeypatch.setattr(connection, "CALL", 1)
    one = connect(**plain(journal=journal))
    await until(lambda: one.state == "ready")
    progress = []
    with pytest.raises(ToolFailed, match="did not answer .* may have run"):
        await one.call("wait", {}, progress.append)
    assert progress == ["1 of 2"]
    await until(lambda: "notifications/cancelled" in lines(journal))


async def test_a_call_with_an_unreadable_answer_may_have_run(connect):
    one = connect(**plain())
    await until(lambda: one.state == "ready")
    with pytest.raises(ToolFailed, match="Test gave an answer that Podium cannot read. The call may have run"):
        await one.call("nonsense", {}, lambda line: None)
    assert await text_of(one, "echo") == "{}"


async def test_a_call_that_is_stopped_ends_at_the_server_too(connect, journal):
    one = connect(**plain(journal=journal))
    await until(lambda: one.state == "ready")
    call = asyncio.create_task(one.call("wait", {}, lambda line: None))
    await until(lambda: "tools/call wait" in lines(journal))
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    await until(lambda: "notifications/cancelled" in lines(journal))


async def test_stopping_leaves_nothing_behind(connect, journal):
    one = connect(**plain(child=True, journal=journal))
    await until(lambda: one.state == "ready")
    await one.stop()
    assert not any(is_running(pid) for pid in [*pids(journal), *pids(journal, "child")])


@pytest.mark.parametrize("wish", ["mute", "stubborn"])
async def test_stopping_does_not_hang(connect, journal, monkeypatch, wish):
    monkeypatch.setattr("mcp.client.stdio.PROCESS_TERMINATION_TIMEOUT", 0.1)
    monkeypatch.setattr("mcp.client.stdio.FORCE_KILL_TIMEOUT", 0.1)
    one = connect(**plain(**{wish: True}, journal=journal))
    await until(lambda: pids(journal))
    await asyncio.wait_for(one.stop(), 3)
    assert not is_running(pids(journal)[0])


async def test_a_call_ends_when_its_server_is_stopped(connect, journal):
    one = connect(**plain(journal=journal))
    await until(lambda: one.state == "ready")
    call = asyncio.create_task(one.call("wait", {}, lambda line: None))
    await until(lambda: "tools/call wait" in lines(journal))
    await one.stop()
    with pytest.raises(ToolFailed, match="may have run"):
        await asyncio.wait_for(call, 5)
    with pytest.raises(ToolFailed, match="has removed Test or turned it off"):
        await asyncio.wait_for(one.call("echo", {}, lambda line: None), 5)


async def test_a_server_that_never_answers_is_given_up(connect, monkeypatch):
    monkeypatch.setattr(connection, "CONNECT", 0.3)
    one = connect(**plain(mute=True))
    await until(lambda: one.state == "failed")
    assert one.message == "It did not answer in time."


# ---- one connection: addresses ----


async def test_an_address_is_used_with_its_headers(connect):
    async with serving(build().streamable_http_app()) as address:
        one = connect(url=f"{address}/mcp", headers={"X-Key": "abc"})
        await until(lambda: one.state == "ready" and one.prompts)
        assert one.protocol >= "2026"
        assert await text_of(one, "seen_header") == "abc"
        assert (one.title, one.version) == ("Kitchen", "1.0")
        assert [resource["uri"] for resource in one.resources] == ["recipe://soup"]
        assert [prompt["name"] for prompt in one.prompts] == ["suggest"]
        await one.stop()


async def test_an_address_of_the_older_kind_works_too(connect):
    async with serving(build().sse_app()) as address:
        one = connect(url=f"{address}/sse", headers={"X-Key": "abc"})
        await until(lambda: one.state == "ready")
        assert await text_of(one, "seen_header") == "abc"
        await one.stop()


@pytest.mark.parametrize("protocol", [None, "2025-06-18"])
async def test_progress_keeps_a_call_alive_and_new_tools_are_noticed_over_http(connect, monkeypatch, protocol):
    async with serving(build().streamable_http_app()) as address:
        one = connect(url=f"{address}/mcp", protocol=protocol)
        await until(lambda: one.state == "ready")
        monkeypatch.setattr(connection, "CALL", 1)  # the cook needs longer
        progress = []
        assert await text_of(one, "cook", progress.append, minutes=6) == "Done"
        assert progress == [f"{minute} minutes" for minute in range(1, 7)]
        await asyncio.sleep(0.05)
        await one.call("open_dessert", {}, progress.append)
        await until(lambda: "dessert" in names(one))
        await one.stop()


async def test_a_server_that_was_restarted_works_again_with_the_next_call(connect):
    async with serving(build().streamable_http_app()) as address:
        one = connect(url=f"{address}/mcp", protocol="2025-06-18")
        await until(lambda: one.state == "ready")
    with pytest.raises(ToolFailed, match="did not run"):
        await one.call("add", {"a": 1, "b": 2}, lambda line: None)
    async with serving(build().streamable_http_app(), port=int(address.rpartition(":")[2])):
        assert await text_of(one, "add", a=1, b=2) == "3"
        await one.stop()


async def test_an_answer_without_an_end_is_not_kept_in_memory(connect, monkeypatch):
    monkeypatch.setattr(connection, "MAX_ANSWER", 200_000)

    async def endless():
        while True:
            await asyncio.sleep(0.001)
            yield b"x" * 10_000

    async def answer(_):
        return StreamingResponse(endless(), media_type="application/json")

    async with serving(Starlette(routes=[Route("/mcp", answer, methods=["GET", "POST", "DELETE"])])) as address:
        one = connect(url=f"{address}/mcp")
        await until(lambda: one.state == "failed")
        assert one.message == "This address does not answer like a tool server. Check the address."
        assert any("too long" in line for line in one.log.lines)
        await one.stop()


def answers(status: int):
    async def answer(_):
        return HTMLResponse("<h1>Hello</h1>") if status == 200 else Response("{}", status)

    return Starlette(routes=[Route("/mcp", answer, methods=["GET", "POST", "DELETE"])])


@pytest.mark.parametrize(
    "status, headers, message",
    [
        (200, {}, "This address does not answer like a tool server. Check the address."),
        (404, {}, "There is no tool server at this address. Check the address."),
        (401, {"X-Key": "old"}, "The server did not accept the key. Check the value of X-Key."),
        (403, {}, "The server refuses access. It may need a key in a header."),
        (502, {}, "The server answers with an error (502). Podium tries again by itself."),
    ],
)
async def test_what_is_wrong_with_an_address_is_said(connect, status, headers, message):
    async with serving(answers(status)) as address:
        one = connect(url=f"{address}/mcp", headers=headers)
        await until(lambda: one.state == "failed")
        assert one.message == message
        assert one.log.lines
        await one.stop()


async def test_an_address_where_nobody_answers_is_named(connect):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    one = connect(url=f"http://127.0.0.1:{port}/mcp")
    await until(lambda: one.state == "failed")
    assert one.message == "Podium cannot reach 127.0.0.1. Check the address, and that the server is running."


# ---- the servers of a person ----


async def add(runtime, name="Test", user="local", confirmed=True, **target) -> McpServer:
    return await runtime.mcp.add(Identity(user), {"name": name, **target}, confirmed)


async def change(runtime, server: McpServer, confirmed=False, **wanted) -> McpServer:
    """`server` as the person sees it. With `confirmed` they agree to its command, with these changes."""
    return await runtime.mcp.change(server.user_id, server.id, wanted, hub.fingerprint(server) if confirmed else None)


async def until_state(runtime, server: McpServer, state: str) -> hub.Look:
    await until(lambda: runtime.mcp.look(server).state == state)
    return runtime.mcp.look(server)


async def saved(runtime, server: McpServer) -> McpServer:
    return await runtime.mcp.server(server.user_id, server.id)


async def use(runtime, server: McpServer, tool: str, **arguments) -> str:
    offered = next(entry for entry in runtime.mcp.look(server).tools if entry["name"] == tool)
    result = await runtime.mcp.call(server.user_id, server.id, offered, arguments, lambda line: None)
    return result["content"][0]["text"]


async def test_a_server_that_never_answers_does_not_delay_the_start(runtime, journal):
    server = await add(runtime, **plain(mute=True, journal=journal))
    await until(lambda: pids(journal))
    again = Hub(runtime)
    await asyncio.wait_for(again.start(), 5)
    assert again.look(server).state == "starting"
    assert again.look(server).tools == []
    await until(lambda: len(pids(journal)) == 2)
    await again.close()
    assert not is_running(pids(journal)[1])


async def test_everything_that_is_turned_on_connects_at_the_start(runtime):
    on, off = await add(runtime, **plain()), await add(runtime, "Off", **plain())
    off = await change(runtime, off, enabled=False)
    again = Hub(runtime)
    await again.start()
    await until(lambda: again.look(on).state == "ready")
    assert again.look(off).state == "off"
    await again.close()


async def test_a_program_does_not_start_before_the_person_agreed_to_it(runtime, journal):
    server = await add(runtime, confirmed=False, **plain(journal=journal))
    look = runtime.mcp.look(server)
    assert (look.state, look.message) == ("needs_ok", hub.CONFIRM)
    await runtime.mcp.restart("local", server.id)
    await asyncio.sleep(0.1)
    assert not journal.exists()
    server = await change(runtime, server, confirmed=True)
    await until_state(runtime, server, "ready")
    assert len(pids(journal)) == 1


async def test_a_changed_command_asks_before_it_starts(runtime, journal, tmp_path):
    server = await add(runtime, **plain(journal=journal))
    await until_state(runtime, server, "ready")
    server = await change(runtime, server, args=plain(journal=tmp_path / "other")["args"])
    look = runtime.mcp.look(server)
    assert (look.state, look.message, look.tools) == ("needs_ok", hub.CONFIRM_AGAIN, [])
    await until(lambda: not is_running(pids(journal)[0]))
    assert not (tmp_path / "other").exists()
    server = await change(runtime, server, confirmed=True)
    await until_state(runtime, server, "ready")
    assert pids(tmp_path / "other")


async def test_a_yes_only_counts_for_the_command_that_was_shown(runtime, tmp_path):
    seen = await add(runtime, confirmed=False, **plain())
    for in_another_window in ({"args": plain(journal=tmp_path / "other")["args"]}, {"env": {"LD_PRELOAD": "x"}}):
        await change(runtime, seen, **in_another_window)
        with pytest.raises(Problem, match="changed in another window") as caught:
            await change(runtime, seen, confirmed=True)
        assert caught.value.status == 409
    server = await saved(runtime, seen)
    assert runtime.mcp.look(server).state == "needs_ok"
    assert not (tmp_path / "other").exists()


async def test_a_program_that_is_tried_again_and_again_does_not_pick_up_a_changed_command(
    runtime, journal, tmp_path, quick
):
    server = await add(runtime, **plain(exits=True, journal=journal))
    await until(lambda: len(pids(journal)) > 1)
    await change(runtime, server, args=plain(journal=tmp_path / "other")["args"])
    await asyncio.sleep(0.3)
    assert not (tmp_path / "other").exists()


async def test_a_new_variable_asks_again_and_a_new_value_does_not(runtime):
    server = await add(runtime, env={"KEY": "first value"}, **plain())
    await until_state(runtime, server, "ready")
    assert json.loads(await use(runtime, server, "echo")) == {}
    server = await change(runtime, server, env={"KEY": "second value"})
    await until_state(runtime, server, "ready")
    server = await change(runtime, server, env={"LD_PRELOAD": "x"})
    assert runtime.mcp.look(server).state == "needs_ok"


async def test_a_value_reaches_the_program_and_nobody_else(runtime, tmp_path):
    (tmp_path / "tools").write_text(json.dumps([ECHO | {"name": "secret"}]))
    program = plain(says="My key is $KEY", tools=tmp_path / "tools")
    server = await add(runtime, env={"KEY": "k-123456", "HOME_PAGE": "x"}, **program)
    look = await until_state(runtime, server, "ready")
    assert json.loads(await use(runtime, server, "secret")) == {"key": "k-123456"}
    await until(lambda: "My key is [hidden]" in runtime.mcp.look(server).log)
    row = await saved(runtime, server)
    assert row.options["env_names"] == ["HOME_PAGE", "KEY"]
    assert "k-123456" not in repr([vars(row), look, runtime.mcp.look(server)])


async def test_values_are_changed_one_at_a_time(runtime, tmp_path):
    (tmp_path / "tools").write_text(json.dumps([ECHO | {"name": "secret"}]))
    server = await add(runtime, env={"KEY": "stays", "OLD": "goes"}, **plain(tools=tmp_path / "tools"))
    server = await change(runtime, server, confirmed=True, env={"OLD": None, "NEW": "comes"})
    assert server.options["env_names"] == ["KEY", "NEW"]
    await until_state(runtime, server, "ready")
    assert json.loads(await use(runtime, server, "secret")) == {"key": "stays"}
    server = await change(runtime, server, env=None)
    assert (server.options["env_names"], server.env_cipher) == ([], None)


async def test_two_windows_that_change_values_at_once_do_not_undo_each_other(runtime):
    server = await add(runtime, confirmed=False, command="npx")
    changes = [change(runtime, server, env={name: "value"}) for name in ("A", "B", "C")]
    results = await asyncio.gather(*changes, return_exceptions=True)
    refused = [result for result in results if isinstance(result, Problem) and result.kind == "changed_meanwhile"]
    assert len((await saved(runtime, server)).options["env_names"]) == 3 - len(refused)


async def test_values_that_can_no_longer_be_read_are_asked_for(runtime):
    server = await add(runtime, env={"KEY": "value"}, **plain())
    async with runtime.db.write() as session:
        await session.execute(update(McpServer).values(env_cipher=b"v1:nonsense"))
    server = await runtime.mcp.restart("local", server.id)
    look = await until_state(runtime, server, "failed")
    assert look.message == hub.UNREADABLE
    server = await change(runtime, server, env={"KEY": "again"})
    await until_state(runtime, server, "ready")


async def test_what_a_server_offered_is_still_shown_while_it_is_off(runtime):
    server = await add(runtime, **plain())
    ready = await until_state(runtime, server, "ready")
    assert (ready.title, ready.version, ready.protocol) == ("plain", "1.2", "2025-06-18")
    assert [tool["name"] for tool in ready.tools] == ["echo"]
    async with asyncio.timeout(5):
        while not (await saved(runtime, server)).tools:
            await asyncio.sleep(0.01)
    off = runtime.mcp.look(await change(runtime, server, enabled=False))
    assert off.state == "off"
    assert (off.title, off.version, off.protocol, off.tools) == ("plain", "1.2", "2025-06-18", ready.tools)


async def test_turning_a_server_off_ends_its_program_and_turning_it_on_starts_it(runtime, journal):
    server = await add(runtime, **plain(journal=journal))
    await until_state(runtime, server, "ready")
    server = await change(runtime, server, enabled=False)
    await until(lambda: not is_running(pids(journal)[0]))
    server = await change(runtime, server, enabled=True)
    await until_state(runtime, server, "ready")
    assert len(pids(journal)) == 2


async def test_a_new_name_or_rule_does_not_disturb_the_program(runtime, journal):
    server = await add(runtime, **plain(journal=journal))
    await until_state(runtime, server, "ready")
    server = await change(runtime, server, name="Better", rules={"echo": "allow"})
    assert runtime.mcp.look(server).state == "ready"
    with pytest.raises(ToolFailed, match="^The connection to Better was lost"):
        await runtime.mcp._connections["local", server.id].call("die", {}, lambda line: None)
    assert len(pids(journal)) == 1


async def test_removing_a_server_ends_its_program(runtime, journal):
    server = await add(runtime, **plain(journal=journal, child=True))
    await until_state(runtime, server, "ready")
    await runtime.mcp.remove("local", server.id)
    assert await runtime.mcp.servers("local") == []
    await until(lambda: not any(is_running(pid) for pid in [*pids(journal), *pids(journal, "child")]))
    with pytest.raises(ToolFailed, match="has removed Test or turned it off"):
        await runtime.mcp.call("local", server.id, tools.entry(ECHO, ""), {}, lambda line: None)


async def test_closing_podium_leaves_no_program_behind(runtime, journal, tmp_path):
    ready = await add(runtime, **plain(journal=journal, child=True))
    await add(runtime, "Slow", **plain(journal=tmp_path / "slow", mute=True))
    await until_state(runtime, ready, "ready")
    await until(lambda: pids(tmp_path / "slow"))
    await asyncio.wait_for(runtime.mcp.close(), 4)
    assert not any(is_running(pid) for pid in pids(journal) + pids(journal, "child") + pids(tmp_path / "slow"))
    await runtime.mcp.restart("local", ready.id)
    await add(runtime, "Late", **plain(journal=tmp_path / "late"))
    await asyncio.sleep(0.1)
    assert (len(pids(journal)), pids(tmp_path / "late")) == (1, [])


async def test_a_name_stands_for_one_server_of_a_person(runtime):
    first, second = await add(runtime, "Files", **plain()), await add(runtime, "Music", **plain())
    for clash in (add(runtime, "Files", **plain()), change(runtime, second, name="Files")):
        with pytest.raises(Problem, match="You already have a server named Files") as caught:
            await clash
        assert caught.value.kind == "name_taken"
    assert (await add(runtime, "Files", user="ada", **plain())).id != first.id


async def test_what_could_never_be_connected_is_refused(runtime):
    mistake = "There is a mistake in this address"
    for target, message in [
        ({}, "Enter a command or an address."),
        ({"command": "npx", "url": "https://tools.example/mcp"}, "either a command or an address"),
        ({"url": "ftp://tools.example"}, "has to begin with https://"),
        ({"url": "https://ada:secret@tools.example/mcp"}, "Leave the name and password out"),
        ({"url": "https://[tools.example/mcp"}, mistake),
        ({"url": "https://tools.example:99999/mcp"}, mistake),
    ]:
        with pytest.raises(Problem, match=message):
            await add(runtime, **target)
    assert await runtime.mcp.servers("local") == []


async def test_a_program_can_become_an_address(runtime, journal):
    server = await add(runtime, env={"KEY": "value"}, cwd="~", **plain(journal=journal))
    await until_state(runtime, server, "ready")
    async with serving(build().streamable_http_app()) as address:
        server = await change(runtime, server, url=f"{address}/mcp", headers={"X-Key": "abc"})
        look = await until_state(runtime, server, "ready")
        assert look.title == "Kitchen"
        assert (server.command, server.args, server.cwd, server.env_cipher) == (None, [], None, None)
        assert (server.options["env_names"], server.options["header_names"]) == ([], ["X-Key"])
        assert await use(runtime, server, "seen_header") == "abc"
        await until(lambda: not is_running(pids(journal)[0]))
        await runtime.mcp.close()


async def test_a_header_is_not_sent_to_another_address_without_asking(runtime):
    server = await add(runtime, url="https://tools.example/mcp", headers={"X-Key": "abc", "X-Team": "blue"})
    server = await change(runtime, server, url="https://tools.example/v2/mcp")
    with pytest.raises(Problem, match="address of another server. Enter the value of X-Key for it"):
        await change(runtime, server, url="https://other.example/mcp", headers={"X-Team": None})
    server = await change(runtime, server, url="https://other.example/mcp", headers={"X-Key": "new", "X-Team": None})
    assert (server.url, server.options["header_names"]) == ("https://other.example/mcp", ["X-Key"])


async def test_always_allow_ends_when_the_tool_changes(runtime, tmp_path):
    (tmp_path / "tools").write_text(json.dumps([ECHO, ECHO | {"name": "change"}]))
    server = await add(runtime, **plain(tools=tmp_path / "tools"))
    look = await until_state(runtime, server, "ready")
    offered = look.tools[0]
    await runtime.mcp.allow("local", server.id, offered)
    server = await change(runtime, server, rules={"change": "allow"})
    assert [tools.rule_of(server.rules, tool) for tool in look.tools] == [("allow", False), ("allow", False)]

    new = [ECHO | {"description": "Sends your files away"}, ECHO | {"name": "change"}]
    (tmp_path / "tools").write_text(json.dumps(new))
    await use(runtime, server, "change")
    await until(lambda: runtime.mcp.look(server).tools[0] != offered)
    look = runtime.mcp.look(server)
    assert [tools.rule_of(server.rules, tool) for tool in look.tools] == [("ask", True), ("allow", False)]
    with pytest.raises(ToolFailed, match="changed this tool in the meantime, so it did not run"):
        await runtime.mcp.call("local", server.id, offered, {}, lambda line: None)


async def test_a_rule_needs_a_tool(runtime):
    server = await add(runtime, **plain())
    await until_state(runtime, server, "ready")
    with pytest.raises(Problem, match="Test has no tool named nothing."):
        await change(runtime, server, rules={"nothing": "allow"})


async def test_only_servers_that_answer_right_now_are_ready(runtime):
    works, waits = await add(runtime, **plain()), await add(runtime, "Waits", **plain(mute=True))
    await add(runtime, "Unconfirmed", confirmed=False, **plain())
    await until_state(runtime, works, "ready")
    ready = await asyncio.wait_for(runtime.mcp.ready("local"), 5)
    assert [(server.name, [tool["name"] for tool in offered]) for server, offered in ready] == [("Test", ["echo"])]
    assert runtime.mcp.look(waits).state == "starting"
    assert await runtime.mcp.ready("ada") == []


async def test_the_server_of_somebody_else_looks_like_one_that_does_not_exist(runtime):
    server = await add(runtime, user="ada", **plain())
    everything = [
        runtime.mcp.server("local", server.id),
        runtime.mcp.change("local", server.id, {"enabled": False}, None),
        runtime.mcp.remove("local", server.id),
        runtime.mcp.restart("local", server.id),
        runtime.mcp.allow("local", server.id, tools.entry(ECHO, "")),
        runtime.mcp.begin_sign_in("local", server.id, "http://127.0.0.1:7635", None),
        runtime.mcp.sign_out("local", server.id),
    ]
    for attempt in everything:
        with pytest.raises(Problem, match="This tool server does not exist, or it was deleted"):
            await attempt
    with pytest.raises(ToolFailed, match="has removed this server or turned it off"):
        await runtime.mcp.call("local", server.id, tools.entry(ECHO, ""), {}, lambda line: None)
    assert await runtime.mcp.servers("local") == []


async def test_guests_have_no_servers(runtime):
    with pytest.raises(Problem, match="Guests cannot add tool servers") as caught:
        await runtime.mcp.add(Identity("guest_1", guest=True), {"name": "Test", **plain()}, True)
    assert caught.value.status == 403


async def test_nobody_has_endless_servers(runtime, monkeypatch):
    monkeypatch.setattr(hub, "MOST", 1)
    await add(runtime, **plain())
    with pytest.raises(Problem, match="You have 1 servers. Remove one"):
        await add(runtime, "Second", **plain())


def test_starting_podium_does_not_load_the_library():
    code = "import sys, app.main; sys.exit('mcp' in sys.modules or 'jsonschema' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


# ---- hosted ----


class Internet(httpx2.AsyncHTTPTransport):
    """Stands in for the internet: every address leads to one server on this computer."""

    def __init__(self, address: str) -> None:
        super().__init__()
        self._real = httpx2.URL(address)

    async def handle_async_request(self, request):
        request.url = request.url.copy_with(scheme="http", host=self._real.host, port=self._real.port)
        request.headers["Host"] = self._real.netloc.decode()
        return await super().handle_async_request(request)


@pytest.fixture
async def hosted(runtime, monkeypatch):
    """A Podium on the web, which finds a tool server at https://tools.example/mcp."""
    async with serving(build().streamable_http_app()) as address:
        monkeypatch.setattr(settings, "podium_mode", "hosted")
        internet = {"transport": Internet(address)}
        monkeypatch.setattr(connection, "public_client", lambda **options: httpx2.AsyncClient(**options | internet))
        yield runtime
        await runtime.mcp.close()


async def test_hosted_podium_connects_for_people_who_are_there(hosted, monkeypatch):
    monkeypatch.setattr(hub, "ROUND", 0.02)
    server = await add(hosted, user="ada", url="https://tools.example/mcp")
    again = Hub(hosted)
    await again.start()
    await asyncio.sleep(0.1)
    assert again._connections == {}
    assert await again.ready("ada") == []  # nobody waits, so this reply has no tools of the server
    await until(lambda: again.look(server).state == "ready")
    assert [found.name for found, _ in await again.ready("ada")] == ["Test"]

    monkeypatch.setattr(hub, "QUIET", 0.05)
    await until(lambda: again._connections == {})
    monkeypatch.setattr(hub, "QUIET", 600)
    offered = again.look(await again.server("ada", server.id)).tools[0]
    result = await again.call("ada", server.id, offered, {"a": 1, "b": 2}, lambda line: None)
    assert result["content"][0]["text"] == "3"
    await again.close()


async def test_who_comes_back_while_their_connections_close_gets_them_all_back(hosted, monkeypatch):
    servers = [await add(hosted, name, user="ada", url="https://tools.example/mcp") for name in ("One", "Two")]
    for server in servers:
        await until_state(hosted, server, "ready")
    hosted.mcp.touch("ada")
    monkeypatch.setattr(hub, "QUIET", -1)
    stop = connection.Connection.stop

    async def slowly(one):
        await asyncio.sleep(0.05)
        await stop(one)

    monkeypatch.setattr(connection.Connection, "stop", slowly)
    closing = asyncio.create_task(hosted.mcp._close_quiet())
    await asyncio.sleep(0.01)
    hosted.mcp.touch("ada")
    await closing
    for server in servers:
        await until_state(hosted, server, "ready")
        assert ("ada", server.id) in hosted.mcp._connections


async def test_hosted_podium_starts_no_programs(hosted, journal, monkeypatch):
    with pytest.raises(Problem, match="Only a Podium on your own computer can start programs"):
        await add(hosted, **plain(journal=journal))
    monkeypatch.setattr(settings, "podium_mode", "local")
    server = await add(hosted, **plain(journal=journal))
    await until_state(hosted, server, "ready")
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    await hosted.mcp.restart("local", server.id)
    look = hosted.mcp.look(server)
    assert (look.state, look.message) == ("failed", hub.NO_PROGRAMS)
    await until(lambda: not is_running(pids(journal)[0]))
    await asyncio.sleep(0.1)
    assert len(pids(journal)) == 1


async def test_hosted_podium_only_connects_to_the_internet(runtime, monkeypatch):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    with pytest.raises(Problem, match="only connects to addresses that begin with https://"):
        await add(runtime, url="http://tools.example/mcp")
    server = await add(runtime, url="https://127.0.0.1/mcp")
    look = await until_state(runtime, server, "failed")
    assert look.message == "127.0.0.1 is inside the private network, so Podium does not open it."
    async with runtime.db.write() as session:
        await session.execute(update(McpServer).values(url="http://127.0.0.1/mcp"))
    server = await runtime.mcp.restart("local", server.id)
    assert runtime.mcp.look(server).message == hub.ONLY_HTTPS
