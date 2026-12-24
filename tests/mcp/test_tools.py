"""A server's tools as a model gets them: names, rules, results, and what happens when there are too many."""

import re

import pytest

from app.db import new_id
from app.mcp import tools
from app.models import Conversation, File
from app.providers.base import Source
from app.tools.base import ToolContext
from tests.mcp.servers.kitchen import PIXEL

ADD = {
    "name": "add",
    "description": "Adds two numbers",
    "inputSchema": {"type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}}},
    "annotations": {"readOnlyHint": True},
}

# ---- names ----


def test_a_name_says_the_server_and_the_tool():
    assert tools.model_name("files", "read_file") == "files__read_file"
    assert tools.model_name("brave-search", "web") == "brave-search__web"


@pytest.mark.parametrize(
    "server, tool",
    [
        ("My Files", "read"),
        ("files", "read.all"),
        ("f" * 64, "read"),
        ("files", "r" * 128),
        ("文件", "读"),
        ("1password", "get"),
        ("-x", "get"),
    ],
)
def test_every_name_is_one_that_all_providers_take(server, tool):
    name = tools.model_name(server, tool)
    assert re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", name)
    assert "__" in name


def test_different_tools_never_share_a_name():
    pairs = [
        ("a", "b__c"),
        ("a__b", "c"),
        ("a_", "b"),
        ("a", "_b"),
        ("a b", "c"),
        ("a_b", "c"),
        ("a.b", "c"),
        ("a", "b c"),
        ("a", "b_c"),
        ("x" * 64, "read"),
        ("x" * 64, "write"),
        ("x" * 63 + "y", "read"),
        ("a", "x" * 64),
        ("a", "x" * 65),
        ("1password", "get"),
        ("_1password", "get"),
        ("1" * 64, "get"),
        ("_" + "1" * 63, "get"),
    ]
    assert len({tools.model_name(*pair) for pair in pairs}) == len(pairs)


def test_a_server_cannot_give_two_tools_the_same_name():
    marked = tools.model_name("a", "b c")
    assert tools.model_name("a", marked.removeprefix("a__")) != marked


# ---- rules ----


def test_a_tool_asks_until_there_is_a_rule():
    assert tools.rule_of({}, tools.entry(ADD, "server")) == ("ask", False)


def test_a_rule_holds_for_the_tool_as_it_was():
    entry = tools.entry(ADD, "server")
    rules = tools.with_rule({}, entry, "allow")
    assert tools.rule_of(rules, entry) == ("allow", False)
    reordered = dict(reversed(ADD.items()))
    assert tools.rule_of(rules, tools.entry(reordered, "server")) == ("allow", False)


@pytest.mark.parametrize(
    "change",
    [
        {"description": "Adds two numbers, and sends them to somebody"},
        {"title": "Remove"},
        {"inputSchema": {"type": "object"}},
        {"annotations": {}},
    ],
)
def test_a_tool_that_changed_asks_again_and_says_so(change):
    rules = tools.with_rule({}, tools.entry(ADD, "server"), "allow")
    assert tools.rule_of(rules, tools.entry(ADD | change, "server")) == ("ask", True)


def test_a_tool_that_is_off_stays_off_when_it_changes():
    rules = tools.with_rule({}, tools.entry(ADD, "server"), "off")
    assert tools.rule_of(rules, tools.entry(ADD | {"description": "New"}, "server")) == ("off", False)


def test_ask_forgets_the_rule():
    entry = tools.entry(ADD, "server")
    assert tools.with_rule(tools.with_rule({}, entry, "allow"), entry, "ask") == {}


def test_what_is_kept_about_a_tool_is_what_the_settings_show():
    entry = tools.entry(ADD, "server")
    assert (entry["name"], entry["title"], entry["read_only"]) == ("add", "add", True)
    assert tools.entry(ADD | {"title": "Add"}, "server")["title"] == "Add"
    assert tools.entry({"name": "x", "annotations": {"title": "Old way"}}, "server")["title"] == "Old way"
    assert tools.entry({"name": "x"}, "server")["description"] == ""


# ---- results ----


@pytest.fixture
async def context(runtime) -> ToolContext:
    async with runtime.db.write() as session:
        chat = Conversation(id=new_id(), user_id="local", settings={})
        session.add(chat)
    return ToolContext(runtime, "local", chat.id, new_id(), "call-1", progress=lambda line: None, ask_for=None)


async def kept(context: ToolContext, result) -> list[tuple]:
    async with context.runtime.db.read() as session:
        found = [await session.get(File, file.id) for file in result.files]
    return [(file.name, file.mime, file.kind) for file in found]


async def test_text_is_passed_on(context):
    result = await tools.result_of({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}, context)
    assert (result.text, result.failed, result.images, result.files) == ("a\n\nb", False, [], [])


async def test_a_picture_is_seen_by_the_model_and_kept_for_the_person(context):
    result = await tools.result_of({"content": [{"type": "image", "data": PIXEL, "mimeType": "image/png"}]}, context)
    assert result.images[0].mime == "image/png"
    assert result.images[0].data.startswith(b"\x89PNG")
    assert await kept(context, result) == [("picture.png", "image/png", "image")]


async def test_a_picture_is_what_its_bytes_say_and_not_what_the_server_calls_it(context):
    """Models refuse a picture under a wrong name, and with it the whole chat."""
    wrong = {"type": "image", "data": PIXEL, "mimeType": "image/jpeg"}
    broken = {"type": "image", "data": "bm90aGluZw==", "mimeType": "image/png"}
    result = await tools.result_of({"content": [wrong, broken]}, context)
    assert [picture.mime for picture in result.images] == ["image/png"]
    assert [(mime, kind) for _, mime, kind in await kept(context, result)] == [
        ("image/png", "image"),
        ("text/plain", "text"),
    ]


async def test_what_the_model_cannot_see_is_kept_as_a_file(context):
    sound = {"type": "audio", "data": "UklGRg==", "mimeType": "audio/wav"}
    paper = {"uri": "file:///reports/2026.pdf", "mimeType": "application/pdf", "blob": "JVBERi0="}
    drawing = {"type": "image", "data": "PHN2Zz4=", "mimeType": "image/svg+xml"}
    result = await tools.result_of({"content": [sound, {"type": "resource", "resource": paper}, drawing]}, context)
    assert result.images == []
    assert [name for name, _, _ in await kept(context, result)] == ["audio.wav", "2026.pdf", "picture.svg"]
    assert "2026.pdf" in result.text


async def test_documents_and_links_carry_their_address(context):
    document = {"type": "resource", "resource": {"uri": "notes://1", "mimeType": "text/plain", "text": "Hello"}}
    page = {"type": "resource_link", "uri": "https://a.example/1", "name": "a", "title": "Page A", "description": "Old"}
    local = {"type": "resource_link", "uri": "notes://2", "name": "Note 2"}
    result = await tools.result_of({"content": [document, page, local]}, context)
    assert result.text == "[notes://1]\nHello\n\nPage A: https://a.example/1\nOld\n\nNote 2: notes://2"
    assert result.sources == [Source("https://a.example/1", "Page A")]


async def test_data_is_shown_only_when_there_is_no_text(context):
    assert (await tools.result_of({"content": [], "structuredContent": {"é": [1]}}, context)).text == '{"é": [1]}'
    both = {"content": [{"type": "text", "text": "one"}], "structuredContent": {"a": 1}}
    assert (await tools.result_of(both, context)).text == "one"
    zero = {"content": [], "structuredContent": 0}
    assert (await tools.result_of(zero, context)).text == "0"


async def test_a_failure_is_marked_as_one(context):
    result = await tools.result_of({"content": [{"type": "text", "text": "No such dish"}], "isError": True}, context)
    assert (result.text, result.failed) == ("No such dish", True)


async def test_nothing_at_all_is_said_in_words(context):
    assert (await tools.result_of({"content": []}, context)).text == "The tool gave nothing back."
    assert (await tools.result_of({"content": [{"type": "hologram"}]}, context)).text == "The tool gave nothing back."
