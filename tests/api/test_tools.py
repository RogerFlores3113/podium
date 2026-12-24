"""The built-in tools, the search engines and the keys, as the settings show them."""

import sys
from importlib.machinery import ModuleSpec
from types import ModuleType

import pytest
from sqlalchemy import select

from app.auth import Identity
from app.db import new_id
from app.models import Connection, Conversation, File, Secret
from app.services import keys, skills, user_settings
from app.tools import python, tools_for
from app.tools.base import ToolScope

ME, OTHER = Identity("local"), Identity("someone-else")
KEY = "tvly-0123456789abcdef"

ORDER = [
    "web_search",
    "read_page",
    "search_files",
    "read_file",
    "search_chats",
    "read_chat",
    "search_memories",
    "save_memory",
    "use_skill",
    "create_image",
    "run_python",
]


@pytest.fixture
def listed(client):
    """The answer of a route, by name or id."""

    async def listed(path: str, by: str = "name") -> dict[str, dict]:
        answer = await client.get(path)
        assert answer.status_code == 200, answer.text
        return {row[by]: row for row in answer.json()}

    return listed


@pytest.fixture
def missing(listed):
    async def missing() -> dict[str, str]:
        """The tools that cannot be used now, each with what it needs."""
        return {name: tool["missing"] for name, tool in (await listed("/api/tools")).items() if tool["missing"]}

    return missing


@pytest.fixture
def offered(runtime):
    async def offered() -> dict[str, str]:
        """What a chat of this person really gets, each tool with its rule."""
        async with runtime.db.write() as session:
            chosen = await user_settings.load(session, "local")
            chat = Conversation(id=new_id(), user_id="local")
            session.add(chat)
        off = frozenset(name for name, rule in chosen.tool_rules.items() if rule == "off")
        scope = ToolScope(runtime, ME, chat, web=True, memory=chosen.memory, off=off, settings=chosen)
        return {tool.name: tool.rule for tool in await tools_for(scope) if tool.server is None}

    return offered


@pytest.fixture
async def everything(runtime, monkeypatch):
    """All that any tool needs: a file in the library, a skill, a model for pictures, and Python."""
    module = ModuleType(python.PACKAGE)
    module.__spec__ = ModuleSpec(python.PACKAGE, None)
    monkeypatch.setitem(sys.modules, python.PACKAGE, module)
    await keys.store(runtime, ME, "e2b", "e2b_0123456789abcdef")
    async with runtime.db.write() as session:
        session.add(a_file("local"))
        await skills.add(session, "local", skills.Folder("greet", "Greets.", "Say hello.", {}))
        studio = Connection(user_id="local", name="S", preset="custom", protocol="openai-chat", base_url="http://s")
        session.add(studio)
        await session.flush()
        model = {"connection_id": str(studio.id), "model_id": "paint-1"}
        await user_settings.change(session, "local", {"image_model": model})


def a_file(user_id: str) -> File:
    return File(
        user_id=user_id, name="a.txt", mime="text/plain", kind="text", storage_path="a", status="ready", text="A"
    )


async def test_every_route_needs_a_session(visitor):
    for method, path in [
        ("GET", "/api/tools"),
        ("GET", "/api/search-engines"),
        ("GET", "/api/secrets"),
        ("PUT", "/api/secrets/tavily"),
        ("DELETE", "/api/secrets/tavily"),
    ]:
        assert (await visitor.request(method, path, json={"value": KEY})).status_code == 401, (method, path)


# ---- tools ----


async def test_the_list_names_every_tool_a_chat_can_have(client, everything, offered, missing):
    tools = (await client.get("/api/tools")).json()
    assert [tool["name"] for tool in tools] == ORDER
    assert {tool["name"]: tool["usual"] for tool in tools} == await offered()
    assert {tool["name"]: tool["rule"] for tool in tools} == await offered()
    assert await missing() == {}
    for tool in tools:
        assert set(tool) == {"name", "title", "description", "rule", "usual", "missing"}
        assert tool["title"] and tool["description"].endswith(".")


async def test_a_new_person_is_told_what_each_tool_waits_for(missing, offered):
    waiting = await missing()
    assert set(waiting) == {"search_files", "read_file", "use_skill", "create_image", "run_python"}
    assert set(waiting) == set(ORDER) - set(await offered())
    assert "skill" in waiting["use_skill"] and "file" in waiting["read_file"]


@pytest.mark.parametrize(
    "chosen, without",
    [
        ({"memory": False}, {"search_chats", "read_chat", "search_memories", "save_memory"}),
        ({"past_chats": False}, {"search_chats", "read_chat"}),
        ({"image_model": None}, {"create_image"}),
        ({"search_engine": "brave"}, {"web_search"}),
        ({"search_engine": "searxng"}, {"web_search"}),
        ({"search_engine": "provider"}, {"web_search"}),
        ({"search_engine": "one-that-is-gone"}, {"web_search"}),
    ],
)
async def test_what_is_missing_is_exactly_what_a_chat_does_not_get(
    client, everything, missing, offered, chosen, without
):
    assert (await client.patch("/api/settings", json=chosen)).status_code == 200
    waiting = await missing()
    assert set(waiting) == without == set(ORDER) - set(await offered())
    assert all(sentence.endswith(".") for sentence in waiting.values())


async def test_the_missing_key_is_named_until_it_is_there(client, missing):
    await client.patch("/api/settings", json={"search_engine": "brave"})
    assert (await missing())[
        "web_search"
    ] == "Brave needs a key before it can search. Add one, or choose another engine."
    await client.patch("/api/settings", json={"search_engine": "searxng"})
    assert "the address of your server" in (await missing())["web_search"]
    await client.put("/api/secrets/searxng", json={"value": "http://127.0.0.1:8080"})
    assert "web_search" not in await missing()


async def test_the_rule_of_the_person_stands_next_to_the_usual_one(client, listed):
    await client.patch("/api/settings", json={"tool_rules": {"read_page": "ask", "save_memory": "off"}})
    tools = await listed("/api/tools")
    assert [(tools[name]["rule"], tools[name]["usual"]) for name in ("read_page", "save_memory", "web_search")] == [
        ("ask", "allow"),
        ("off", "allow"),
        ("allow", "allow"),
    ]


async def test_what_other_people_have_does_not_count(runtime, missing):
    async with runtime.db.write() as session:
        session.add(a_file("someone-else"))
        await skills.add(session, "someone-else", skills.Folder("greet", "Greets.", "Say hello.", {}))
    assert {"search_files", "read_file", "use_skill"} <= set(await missing())


async def test_a_file_without_a_text_is_nothing_to_search(runtime, missing, offered):
    async with runtime.db.write() as session:
        picture = a_file("local")
        picture.text = None
        session.add(picture)
    assert "search_files" in await missing()
    assert "search_files" not in await offered()


# ---- search engines ----


async def test_every_engine_says_what_it_needs_and_whether_it_is_ready(client, listed):
    engines = await listed("/api/search-engines", by="id")
    assert {name: (engine["name"], engine["needs"], engine["ready"]) for name, engine in engines.items()} == {
        "tavily": ("Tavily", "key", False),
        "brave": ("Brave", "key", False),
        "exa": ("Exa", "key", False),
        "searxng": ("SearXNG", "address", False),
        "duckduckgo": ("DuckDuckGo", "nothing", True),
    }
    for engine in engines.values():
        assert (engine["key_url"] or "").startswith("https://") is (engine["needs"] == "key")
        assert engine["description"].endswith(".")
    await client.put("/api/secrets/brave", json={"value": "entered-by-hand-1234"})
    ready = {name for name, engine in (await listed("/api/search-engines", by="id")).items() if engine["ready"]}
    assert ready == {"brave", "duckduckgo"}


# ---- keys ----


async def test_a_key_is_stored_and_never_told_again(client, runtime):
    answer = await client.put("/api/secrets/tavily", json={"value": f" {KEY}\n"})
    row = {"name": "tavily", "hint": "cdef", "from": "saved"}
    assert (answer.status_code, answer.json()) == (200, row)
    answer = await client.get("/api/secrets")
    assert answer.json() == [row]
    assert KEY not in answer.text
    assert await keys.value_of(runtime, ME, "tavily") == KEY


async def test_a_key_from_the_environment_comes_back_when_the_own_one_goes(client, listed, monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "from-the-shell-1234")
    assert await listed("/api/secrets") == {"exa": {"name": "exa", "hint": "1234", "from": "environment"}}
    await client.put("/api/secrets/exa", json={"value": "entered-by-hand-5678"})
    assert (await listed("/api/secrets"))["exa"] == {"name": "exa", "hint": "5678", "from": "saved"}
    assert (await client.delete("/api/secrets/exa")).status_code == 204
    assert (await listed("/api/secrets"))["exa"]["from"] == "environment"


async def test_a_key_that_cannot_be_right_is_refused(client, listed):
    for name, value in [("tavily", "  "), ("tavily", "two words"), ("searxng", "localhost"), ("searxng", "ftp://a.b")]:
        answer = await client.put(f"/api/secrets/{name}", json={"value": value})
        assert answer.status_code == 422, (name, value)
    assert (await client.put("/api/secrets/tavily", json={})).status_code == 422
    assert await listed("/api/secrets") == {}


async def test_a_name_that_podium_does_not_know_does_not_exist(client, runtime):
    assert (await client.put("/api/secrets/openai", json={"value": KEY})).status_code == 404
    assert (await client.delete("/api/secrets/openai")).status_code == 404
    async with runtime.db.read() as session:
        assert await session.scalar(select(Secret)) is None


async def test_the_key_of_someone_else_does_not_exist(client, runtime, listed):
    await keys.store(runtime, OTHER, "brave", KEY)
    assert await listed("/api/secrets") == {}
    assert (await listed("/api/search-engines", by="id"))["brave"]["ready"] is False
    assert (await client.delete("/api/secrets/brave")).status_code == 404
    await client.put("/api/secrets/brave", json={"value": "entered-by-hand-1234"})
    assert await keys.value_of(runtime, OTHER, "brave") == KEY
