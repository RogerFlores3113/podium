"""Letting other apps in: the switches, the tokens, and what to copy into each app."""

import json
import shlex
import uuid

import pytest

from app import config
from app.auth import Identity, ensure_user, new_guest
from app.mcp import tokens
from app.services import user_settings

FREE = [
    "search_chats",
    "read_chat",
    "search_files",
    "search_memories",
    "save_memory",
    "list_models",
    "saved_prompts",
]


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    monkeypatch.setattr(config.settings, "guest_jwt_secret", "s" * 32)


@pytest.fixture
async def member(visitor, runtime, hosted, monkeypatch):
    """A browser of somebody with an account on hosted Podium."""
    me = Identity("user_abc")
    await ensure_user(runtime.db, me)

    async def identify(_token):
        return me

    monkeypatch.setattr("app.api.deps.identify", identify)
    visitor.headers["Authorization"] = "Bearer from-clerk"
    return visitor


ROUTES = [
    ("GET", "/api/mcp/share"),
    ("PATCH", "/api/mcp/share"),
    ("GET", "/api/tokens"),
    ("POST", "/api/tokens"),
    ("DELETE", f"/api/tokens/{uuid.uuid4()}"),
]


def switched_on(answer):
    return [tool["name"] for tool in answer["tools"] if tool["enabled"]]


def ways(answer, kind):
    """What to copy into each app, by the app's id."""
    return {app["id"]: way for app in answer["apps"] for way in app["ways"] if way["kind"] == kind}


async def test_every_route_needs_a_session(visitor):
    for method, path in ROUTES:
        assert (await visitor.request(method, path, json={"name": "x"})).status_code == 401, path


async def test_guests_cannot_let_other_apps_in(visitor, runtime, hosted):
    token, _ = await new_guest(runtime.db)
    visitor.headers["Authorization"] = f"Bearer {token}"
    for method, path in ROUTES:
        refused = await visitor.request(method, path, json={"name": "x"})
        assert refused.status_code == 403, path
        assert refused.json()["error"]["message"].startswith("Guests cannot connect other apps.")


# ---- the switches ----


async def test_sharing_starts_switched_off_and_without_the_tool_that_can_cost_money(client):
    answer = (await client.get("/api/mcp/share")).json()
    assert answer["enabled"] is False
    assert switched_on(answer) == FREE
    assert [tool["name"] for tool in answer["tools"] if not tool["enabled"]] == ["ask_model"]
    assert all(tool["title"] and tool["about"] for tool in answer["tools"])


async def test_only_the_sent_switches_change(client):
    changed = (await client.patch("/api/mcp/share", json={"enabled": True})).json()
    assert changed["enabled"] and switched_on(changed) == FREE
    changed = (await client.patch("/api/mcp/share", json={"tools": ["ask_model", "search_chats"]})).json()
    assert changed["enabled"] and switched_on(changed) == ["search_chats", "ask_model"]
    changed = (await client.patch("/api/mcp/share", json={"enabled": False, "tools": []})).json()
    assert not changed["enabled"] and switched_on(changed) == []
    assert (await client.get("/api/mcp/share")).json() == changed


async def test_switching_sharing_on_fixes_the_list_so_a_later_podium_shares_no_more(client, runtime):
    await client.patch("/api/mcp/share", json={"enabled": True})
    async with runtime.db.read() as session:
        assert (await user_settings.load(session, "local")).share.tools == FREE


async def test_a_tool_that_does_not_exist_is_refused_and_changes_nothing(client):
    refused = await client.patch("/api/mcp/share", json={"enabled": True, "tools": ["search_chats", "rm_rf"]})
    assert refused.status_code == 422
    assert "rm_rf" in refused.json()["error"]["message"]
    assert not (await client.get("/api/mcp/share")).json()["enabled"]


async def test_changing_another_setting_keeps_the_switches(client):
    await client.patch("/api/mcp/share", json={"enabled": True, "tools": ["read_chat"]})
    await client.patch("/api/settings", json={"about": "A baker"})
    answer = (await client.get("/api/mcp/share")).json()
    assert answer["enabled"] and switched_on(answer) == ["read_chat"]


# ---- tokens ----


async def test_a_new_token_is_shown_once(client, runtime):
    made = await client.post("/api/tokens", json={"name": "  Claude Desktop "})
    assert made.status_code == 200
    token = made.json()["token"]
    assert made.json()["name"] == "Claude Desktop"
    async with runtime.db.read() as session:
        assert (await tokens.find(session, token)).user_id == "local"
    listed = await client.get("/api/tokens")
    assert token not in listed.text
    [row] = listed.json()
    assert (row["id"], row["hint"], row["last_used_at"]) == (made.json()["id"], token[-4:], None)


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
async def test_a_token_needs_a_name_of_reasonable_length(client, name):
    assert (await client.post("/api/tokens", json={"name": name})).status_code == 422
    assert (await client.get("/api/tokens")).json() == []


async def test_a_deleted_token_is_gone(client, runtime):
    made = (await client.post("/api/tokens", json={"name": "Cursor"})).json()
    assert (await client.delete(f"/api/tokens/{made['id']}")).status_code == 204
    assert (await client.get("/api/tokens")).json() == []
    async with runtime.db.read() as session:
        assert await tokens.find(session, made["token"]) is None


async def test_somebody_elses_token_is_neither_listed_nor_deleted(client, runtime):
    async with runtime.db.write() as session:
        theirs, _ = await tokens.create(session, "someone-else", "Theirs")
    assert (await client.get("/api/tokens")).json() == []
    refused = await client.delete(f"/api/tokens/{theirs.id}")
    unknown = await client.delete(f"/api/tokens/{uuid.uuid4()}")
    assert refused.status_code == 404 and refused.json() == unknown.json()


# ---- what to copy into other apps ----


async def test_the_instructions_name_the_address_the_browser_used(client):
    answer = (await client.get("/api/mcp/share")).json()
    assert answer["address"] == "http://127.0.0.1:7635/mcp"
    other = (await client.get("/api/mcp/share", headers={"Host": "localhost:8080"})).json()
    assert other["address"] == "http://localhost:8080/mcp"


async def test_every_app_has_both_ways_and_the_token_goes_where_the_placeholder_stands(client):
    answer = (await client.get("/api/mcp/share")).json()
    address, placeholder = answer["address"], answer["placeholder"]
    known = {"claude-desktop", "claude-code", "codex", "cursor", "lm-studio", "vs-code", "other"}
    assert set(ways(answer, "address")) == set(ways(answer, "program")) == known
    for way in ways(answer, "address").values():
        assert address in way["text"]
        assert placeholder in way["how"] + way["text"]
    for way in ways(answer, "program").values():
        assert placeholder not in way["how"] + way["text"]
        assert answer["program"]["command"] in way["text"]
    for app in answer["apps"]:
        for way in app["ways"]:
            assert way["how"].endswith(".")
            if way["format"] == "json":
                assert list(json.loads(way["text"])["mcpServers"]) == ["podium"]


async def test_the_lines_and_files_are_the_ones_each_app_understands(client):
    answer = (await client.get("/api/mcp/share")).json()
    by_address = {name: way["text"] for name, way in ways(answer, "address").items()}
    assert by_address["claude-code"] == (
        "claude mcp add --scope user --transport http podium http://127.0.0.1:7635/mcp "
        '--header "Authorization: Bearer YOUR_TOKEN"'
    )
    assert by_address["codex"] == (
        "codex mcp add podium --url http://127.0.0.1:7635/mcp --bearer-token-env-var PODIUM_TOKEN"
    )
    bridge = json.loads(by_address["claude-desktop"])["mcpServers"]["podium"]
    assert bridge["args"][-4:] == [answer["address"], "--no-oauth", "--header", "Authorization:${PODIUM_AUTH}"]
    assert bridge["env"] == {"PODIUM_AUTH": "Bearer YOUR_TOKEN"}
    remote = {"url": answer["address"], "headers": {"Authorization": "Bearer YOUR_TOKEN"}}
    assert json.loads(by_address["cursor"])["mcpServers"]["podium"] == remote
    assert json.loads(by_address["lm-studio"])["mcpServers"]["podium"] == remote
    assert json.loads(by_address["vs-code"])["mcpServers"]["podium"] == {"type": "http", "tools": ["*"]} | remote


async def test_the_program_finds_the_same_data_and_its_instructions_hold_no_secret(client, runtime, monkeypatch):
    monkeypatch.setenv("PODIUM_DATA_DIR", str(runtime.data_dir))
    monkeypatch.setenv("PODIUM_DATABASE_URL", "postgresql+asyncpg://me:hunter2@db/podium")
    monkeypatch.setenv("PODIUM_SECRET_KEY", "correct horse")
    answer = await client.get("/api/mcp/share")
    env = answer.json()["program"]["env"]
    assert set(env) == {"PODIUM_DATA_DIR", "PODIUM_DATABASE_URL", "PODIUM_SECRET_KEY"}
    assert env["PODIUM_DATA_DIR"] == str(runtime.data_dir)
    assert "hunter2" not in answer.text and "correct horse" not in answer.text
    for way in ways(answer.json(), "program").values():
        assert all(name in way["text"] for name in env)


async def test_a_podium_with_its_usual_data_needs_no_variables(client, monkeypatch):
    for name in ("PODIUM_DATA_DIR", "PODIUM_DATABASE_URL", "PODIUM_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    answer = (await client.get("/api/mcp/share")).json()
    program = answer["program"]
    assert program["env"] == {}
    texts = {name: way["text"] for name, way in ways(answer, "program").items()}
    entry = json.loads(texts["claude-desktop"])["mcpServers"]["podium"]
    assert entry == {"command": program["command"], "args": program["args"]}
    start = shlex.join([program["command"], *program["args"]])
    assert texts["claude-code"] == f"claude mcp add --scope user podium -- {start}"
    assert texts["codex"] == f"codex mcp add podium -- {start}"


async def test_hosted_podium_offers_its_address_and_no_program(member):
    answer = (await member.get("/api/mcp/share")).json()
    assert answer["address"] == "https://127.0.0.1:7635/mcp"
    assert answer["program"] is None
    assert ways(answer, "program") == {} and len(ways(answer, "address")) == 7


async def test_people_on_hosted_podium_have_their_own_switches_and_tokens(member, runtime):
    await ensure_user(runtime.db, Identity("someone-else"))
    async with runtime.db.write() as session:
        await tokens.create(session, "someone-else", "Theirs")
    assert (await member.patch("/api/mcp/share", json={"enabled": True})).json()["enabled"]
    await member.post("/api/tokens", json={"name": "Mine"})
    assert [row["name"] for row in (await member.get("/api/tokens")).json()] == ["Mine"]
