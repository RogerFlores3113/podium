"""Tool servers over HTTP: what can be pasted and added, what is shown, and what never leaves Podium."""

import json
import uuid

import pytest

from app import config
from app.auth import Identity, ensure_user, new_guest
from tests.mcp.servers.helpers import kitchen, lines, plain, serving, until
from tests.mcp.servers.kitchen import build
from tests.mcp.test_sign_in import browse, club

SERVERS = "/api/mcp/servers"
NOBODYS = uuid.UUID(int=1)
ONE = [
    ("PATCH", ""),
    ("DELETE", ""),
    ("POST", "/restart"),
    ("GET", "/log"),
    ("POST", "/sign-in"),
    ("POST", "/sign-out"),
]


@pytest.fixture
def journal(tmp_path):
    return tmp_path / "journal"


@pytest.fixture
def add(client):
    """Adds a server and gives back the answer, which has to be a success."""

    async def add(name="Test", confirmed=True, **target) -> dict:
        answer = await client.post(SERVERS, json={"name": name, "confirmed": confirmed, **target})
        assert answer.status_code == 201, answer.text
        return answer.json()

    return add


@pytest.fixture
def until_state(client, runtime):
    """Waits for a server, and gives it as the interface sees it."""

    async def until_state(server: dict, state: str) -> dict:
        row = await runtime.mcp.server("local", uuid.UUID(server["id"]))
        await until(lambda: runtime.mcp.look(row).state == state)
        listed = (await client.get(SERVERS)).json()
        return next(one for one in listed if one["id"] == server["id"])

    return until_state


async def change(client, server: dict, **changes) -> dict:
    answer = await client.patch(f"{SERVERS}/{server['id']}", json=changes)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def refusal(request, status=422) -> dict:
    answer = await request
    assert answer.status_code == status, answer.text
    return answer.json()["error"]


# ---- who may do what ----


@pytest.mark.parametrize(
    "method, path",
    [
        ("GET", SERVERS),
        ("POST", SERVERS),
        ("POST", f"{SERVERS}/read"),
        ("POST", "/api/mcp/sign-in/finish"),
        *((method, f"{SERVERS}/{NOBODYS}{path}") for method, path in ONE),
    ],
)
async def test_every_route_needs_a_sign_in(visitor, method, path):
    assert (await refusal(visitor.request(method, path, json={}), 401))["kind"] == "signed_out"


async def test_the_server_of_somebody_else_looks_like_one_that_does_not_exist(client, runtime):
    await ensure_user(runtime.db, Identity("ada"))
    theirs = await runtime.mcp.add(Identity("ada"), {"name": "Hers", **plain()}, False)
    assert (await client.get(SERVERS)).json() == []
    for method, path in ONE:
        answers = [
            await refusal(client.request(method, f"{SERVERS}/{server_id}{path}", json={}), 404)
            for server_id in (theirs.id, NOBODYS)
        ]
        assert answers[0] == answers[1], f"{method} {path}"
        assert answers[0]["kind"] == "not_found"
    assert len(await runtime.mcp.servers("ada")) == 1


async def test_guests_can_look_but_not_add(visitor, runtime, monkeypatch):
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    monkeypatch.setattr(config.settings, "guest_jwt_secret", "s" * 32)
    token, _ = await new_guest(runtime.db)
    visitor.headers["Authorization"] = f"Bearer {token}"
    assert (await visitor.get(SERVERS)).json() == []
    wanted = {"name": "Tools", "url": "https://tools.example/mcp"}
    assert (await refusal(visitor.post(SERVERS, json=wanted), 403))["kind"] == "guests_cannot"


# ---- reading what was pasted ----


async def test_a_pasted_config_is_read_and_nothing_is_saved(client):
    entry = {"command": "npx", "args": ["-y", "@brave/search"], "env": {"BRAVE_KEY": "<YOUR_KEY>"}}
    pasted = json.dumps({"mcpServers": {"brave": entry, "docs": {"url": "https://docs.example/mcp"}}})
    answer = await client.post(f"{SERVERS}/read", json={"text": pasted})
    assert answer.status_code == 200
    brave, docs = answer.json()
    assert brave == {
        "name": "brave",
        "command": "npx",
        "args": ["-y", "@brave/search"],
        "cwd": None,
        "env": {"BRAVE_KEY": "<YOUR_KEY>"},
        "url": None,
        "headers": {},
        "missing": [{"name": "BRAVE_KEY", "field": "env", "key": "BRAVE_KEY", "placeholder": "<YOUR_KEY>"}],
        "warning": None,
    }
    assert (docs["url"], docs["command"], docs["missing"]) == ("https://docs.example/mcp", None, [])
    assert (await client.get(SERVERS)).json() == []


async def test_a_text_without_a_server_says_what_to_paste(client):
    error = await refusal(client.post(f"{SERVERS}/read", json={"text": '{"name": 1}'}))
    assert error["message"] == "Podium found no tool server in this text."
    assert error["detail"].startswith("Paste the config")


# ---- adding ----


async def test_a_program_is_added_and_shows_its_tools(client, add, until_state):
    wanted = kitchen()
    added = await add("Kitchen", env={"API_KEY": "top-secret-1"}, **wanted)
    assert (added["state"], added["tools"], added["enabled"]) == ("starting", [], True)
    ready = await until_state(added, "ready")
    assert (ready["title"], ready["version"], ready["message"]) == ("Kitchen", "1.0", None)
    assert ready["protocol"] >= "2025"
    assert (ready["command"], ready["args"], ready["cwd"]) == (wanted["command"], wanted["args"], None)
    assert (ready["env_names"], ready["url"], ready["header_names"]) == (["API_KEY"], None, [])
    assert ready["signed_in"] is False
    assert next(tool for tool in ready["tools"] if tool["name"] == "add") == {
        "name": "add",
        "title": "Add two numbers",
        "description": "The sum of two numbers.",
        "rule": "ask",
        "changed": False,
        "read_only": True,
    }


async def test_a_program_waits_for_the_yes_to_its_command(client, add, until_state, journal):
    server = await add(confirmed=False, **plain(journal=journal))
    assert server["state"] == "needs_ok"
    assert server["message"] == "Podium starts this program after you have confirmed the command."
    assert lines(journal) == []
    await change(client, server, confirmed=server["to_confirm"])
    await until_state(server, "ready")
    changed = await change(client, server, args=[*server["args"], "--more"])
    assert (changed["state"], changed["message"][:20]) == ("needs_ok", "The command changed.")
    window = client.patch(f"{SERVERS}/{server['id']}", json={"confirmed": server["to_confirm"]})
    assert (await refusal(window, 409))["kind"] == "changed_meanwhile"


async def test_values_are_never_given_back(client, add, until_state, runtime):
    async with serving(build().streamable_http_app()) as address:
        program = await add("One", env={"KEY": "secret-in-env"}, **plain(says="I use $KEY"))
        place = await add("Two", url=f"{address}/mcp", headers={"X-Key": "secret-in-header"})
        await until_state(program, "ready")
        await until_state(place, "ready")
        log = (await client.get(f"{SERVERS}/{program['id']}/log")).json()
        assert log == {"lines": ["I use [hidden]"]}
        listed = await client.get(SERVERS)
        assert [one["header_names"] for one in listed.json()] == [[], ["X-Key"]]
        assert "secret-in" not in listed.text
        changed = await client.patch(f"{SERVERS}/{place['id']}", json={"headers": {"X-Key": "secret-in-change"}})
        assert "secret-in" not in changed.text
        await runtime.mcp.close()


@pytest.mark.parametrize(
    "wanted, message",
    [
        ({}, "Enter a command or an address."),
        ({"command": "  "}, "Enter a command or an address."),
        ({"command": "npx", "url": "https://a.example"}, "A server has either a command or an address, not both."),
        ({"url": "ftp://a.example"}, "The address has to begin with https:// or http://."),
        ({"command": "npx", "env": {"A=B": "1"}}, "A variable needs a name"),
        ({"command": "npx", "env": {"": "1"}}, "A variable needs a name"),
        ({"url": "https://a.example", "headers": {"X-Key": "a\r\nHost: b"}}, "A header can only have"),
        ({"url": "https://a.example", "headers": {"X Key": "a"}}, "A header can only have"),
        ({"url": "https://a.example", "headers": {"X-Key": "ключ"}}, "A header can only have"),
        ({"command": "np\0x"}, "Podium did not understand that request."),
        ({"command": "npx", "args": ["a\0b"]}, "Podium did not understand that request."),
        ({"command": "npx", "env": {"A": "a\0b"}}, "Podium did not understand that request."),
        ({"name": "  ", "command": "npx"}, "Podium did not understand that request."),
    ],
)
async def test_what_could_never_work_is_refused(client, wanted, message):
    error = await refusal(client.post(SERVERS, json={"name": "Test"} | wanted))
    assert error["message"].startswith(message)
    assert (await client.get(SERVERS)).json() == []


async def test_a_name_that_is_taken_is_refused(client, add):
    await add(confirmed=False, **plain())
    error = await refusal(client.post(SERVERS, json={"name": " Test ", **plain()}), 409)
    assert error["kind"] == "name_taken"


# ---- changing ----


async def test_a_rule_is_set_and_taken_back(client, add, until_state):
    server = await until_state(await add(**plain()), "ready")
    for rule in ("allow", "off", "ask"):
        [tool] = (await change(client, server, rules={"echo": rule}))["tools"]
        assert (tool["rule"], tool["changed"]) == (rule, False)
    error = await refusal(client.patch(f"{SERVERS}/{server['id']}", json={"rules": {"fly": "allow"}}))
    assert error["message"] == "Test has no tool named fly."


async def test_a_tool_that_changed_says_so(client, add, until_state, tmp_path):
    offers = tmp_path / "tools.json"
    offers.write_text(json.dumps([{"name": "echo", "description": "Old", "inputSchema": {}}]))
    server = await until_state(await add(**plain(tools=offers)), "ready")
    await change(client, server, rules={"echo": "allow"})
    offers.write_text(json.dumps([{"name": "echo", "description": "New", "inputSchema": {}}]))
    restarted = await client.post(f"{SERVERS}/{server['id']}/restart")
    assert (restarted.status_code, restarted.json()["state"]) == (200, "starting")
    [tool] = (await until_state(server, "ready"))["tools"]
    assert (tool["description"], tool["rule"], tool["changed"]) == ("New", "ask", True)


async def test_a_server_is_renamed_turned_off_and_on(client, add, until_state):
    server = await until_state(await add(**plain()), "ready")
    renamed = await change(client, server, name="Better")
    assert (renamed["name"], renamed["state"]) == ("Better", "ready")
    off = await change(client, server, enabled=False)
    assert (off["state"], off["enabled"], len(off["tools"])) == ("off", False, 1)
    await change(client, server, enabled=True)
    await until_state(server, "ready")


async def test_only_what_is_sent_changes_and_null_takes_values_away(client, add):
    server = await add(confirmed=False, env={"A": "1", "B": "2"}, cwd="/tmp", command="npx", args=["x"])
    same = await change(client, server, name=None, enabled=None, args=None, rules=None)
    assert same == server
    fewer = await change(client, server, env={"A": None, "C": "3"}, cwd="")
    assert (fewer["env_names"], fewer["cwd"], fewer["args"]) == (["B", "C"], None, ["x"])
    assert (await change(client, server, env=None))["env_names"] == []


async def test_a_deleted_server_is_gone(client, add):
    server = await add(confirmed=False, **plain())
    assert (await client.delete(f"{SERVERS}/{server['id']}")).status_code == 204
    assert (await client.get(SERVERS)).json() == []
    assert (await refusal(client.delete(f"{SERVERS}/{server['id']}"), 404))["kind"] == "not_found"


async def test_the_log_shows_why_a_program_does_not_start(client, add, until_state):
    server = await until_state(await add(**plain(exits=True, says="No API key")), "failed")
    assert server["message"] == "The program ended right after it started."
    assert "No API key" in (await client.get(f"{SERVERS}/{server['id']}/log")).json()["lines"]


# ---- signing in ----


async def test_the_whole_way_of_a_sign_in(client, add, until_state, runtime):
    page = {"Origin": "http://127.0.0.1:7635"}
    async with club() as (url, _desk):
        server = await until_state(await add("Club", url=url), "sign_in")
        begun = await client.post(f"{SERVERS}/{server['id']}/sign-in", json={}, headers=page)
        back = await browse(begun.json()["url"])
        assert back.startswith("http://127.0.0.1:7635/sign-in/finish/")
        finished = await client.post("/api/mcp/sign-in/finish", json={"address": back})
        assert (finished.status_code, finished.json()["signed_in"]) == (200, True)
        ready = await until_state(server, "ready")
        assert [tool["name"] for tool in ready["tools"]] == ["who"]
        out = await client.post(f"{SERVERS}/{server['id']}/sign-out")
        assert out.json()["signed_in"] is False
        await until_state(server, "sign_in")
        await runtime.mcp.close()


async def test_a_sign_in_that_nobody_began_cannot_be_finished(client):
    address = "http://127.0.0.1:7635/sign-in/finish/abc?code=1&state=2"
    error = await refusal(client.post("/api/mcp/sign-in/finish", json={"address": address}), 409)
    assert error["kind"] == "sign_in_failed"


async def test_there_is_nothing_to_sign_in_to_for_a_program(client, add):
    server = await add(confirmed=False, **plain())
    error = await refusal(client.post(f"{SERVERS}/{server['id']}/sign-in", json={}))
    assert error["message"].startswith("This server is a program")
