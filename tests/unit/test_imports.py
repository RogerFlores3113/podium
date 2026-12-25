"""Reading the files of other apps, and getting them into the database."""

import asyncio
import io
import json
import sqlite3
import sys
import uuid
import zipfile
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import OperationalError

from app.auth import Identity
from app.config import settings
from app.db import now
from app.errors import Problem
from app.models import Conversation, File, Import, Memory, Message, Project, Prompt, Skill, User
from app.runs.parts import plain_text
from app.search import find_messages
from app.services import chats, exports, import_chatgpt, import_claude, imports, memories, user_settings
from app.services.exports import ChatRecord, MessageRecord
from app.services.files import as_part

FIXTURES = Path(__file__).parents[1] / "fixtures"
ZERO = datetime.fromtimestamp(1761000000, UTC)  # when the made-up chats begin


def fixture(name: str) -> list:
    return json.loads((FIXTURES / name).read_text())


def said(message: MessageRecord) -> str:
    return "\n\n".join(part.text for part in message.parts if part.type == "text")


def outline(chat: ChatRecord) -> list[tuple]:
    return [(message.id, message.parent, message.role) for message in chat.messages]


def by_id(chat: ChatRecord) -> dict[str, MessageRecord]:
    return {message.id: message for message in chat.messages}


# ---- ChatGPT ----

UPLOAD, NOTES = "file-Upload1234567890abcdef", "file-Notes1234567890abcdefg"
PAINTING, CHART = "file_00000000aaaa61f7bbbbccccdddd0001", "file-Chart1234567890abcdefg"
PICTURES = [f"{UPLOAD}-fox.png", f"user-abc/{PAINTING}-0a1b.png", f"dalle/{CHART}-0c.webp"]
ASSETS = [*PICTURES, f"{NOTES}-notes.txt", "chat.html"]


def chatgpt(*messages, current=None, **more) -> ChatRecord:
    """A chat of these nodes: (id, parent, role, content, metadata and other fields)."""
    mapping = {}
    for id, parent, role, content, *rest in messages:
        about = dict(rest[0]) if rest else {}
        fields = {name: about.pop(name) for name in ("weight", "recipient", "status") if name in about}
        name = about.pop("name", None)
        content = {"content_type": "text", "parts": [content]} if isinstance(content, str) else content
        message = {"author": {"role": role, "name": name}, "content": content, "metadata": about, **fields}
        mapping[id] = {"id": id, "parent": parent, "children": [], "message": message}
    for id, node in mapping.items():
        if node["parent"] in mapping:
            mapping[node["parent"]]["children"].append(id)
    raw = {"id": "c", "title": "Test", "mapping": mapping, "current_node": current, **more}
    return import_chatgpt.Reader([]).chat(raw)


@pytest.fixture(scope="module")
def chatgpt_chats() -> dict[str, ChatRecord]:
    reader = import_chatgpt.Reader(ASSETS)
    raw = fixture("chatgpt/conversations-000.json") + fixture("chatgpt/conversations-001.json")
    return {(chat.title or "odd"): chat for chat in map(reader.chat, raw)}


def test_a_chatgpt_chat_keeps_its_branches(chatgpt_chats):
    chat = chatgpt_chats["Sourdough starter"]
    assert outline(chat) == [
        ("b-u1", None, "user"),
        ("b-a1", "b-u1", "assistant"),
        ("b-a2", "b-u1", "assistant"),
        ("b-u2", "b-a2", "user"),
        ("b-a4", "b-u2", "assistant"),
        ("b-u1x", None, "user"),
        ("b-a5", "b-u1x", "assistant"),
    ]
    assert chat.leaf == "b-a4"
    assert chat.origin == "chatgpt:6900aaaa-0000-8000-8000-000000000001"
    assert chat.created_at == ZERO and chat.messages[0].created_at == datetime.fromtimestamp(1761000001, UTC)


def test_a_reply_that_went_on_after_its_limit_is_one_text(chatgpt_chats):
    reply = by_id(chatgpt_chats["Sourdough starter"])["b-a4"]
    assert said(reply) == "It is hungry. Feed it twice a day until the smell is gone."


def test_a_chatgpt_reply_says_which_model_wrote_it_and_whether_it_was_stopped(chatgpt_chats):
    messages = by_id(chatgpt_chats["Sourdough starter"])
    assert (messages["b-a2"].model.name, messages["b-a2"].model.connection) == ("o3", "ChatGPT")
    assert (messages["b-a2"].status, messages["b-a5"].status) == ("complete", "stopped")
    assert messages["b-u1"].model is None


def test_thoughts_calls_results_and_answer_become_one_reply(chatgpt_chats):
    chat = chatgpt_chats["Weather in Lisbon"]
    assert [message.id for message in chat.messages] == ["w-u1", "w-a1", "w-u2", "w-a2"]
    thinking, tool, answer, sources = by_id(chat)["w-a1"].parts
    assert thinking.text == "**Checking the forecast**\n\nI should look up the weather.\n\n**Choosing a source**"
    assert thinking.ms == 12_000
    assert (tool.name, tool.title, tool.status) == ("web_run", "web.run", "done")
    assert tool.input == {"search_query": [{"q": "Lisbon weather tomorrow"}]}
    assert [link.url for link in tool.sources] == ["https://weather.example/lisbon", "https://news.example/heat"]
    assert (thinking.step, tool.step, answer.step) == (0, 0, 1)
    assert [link.title for link in sources.items] == ["Lisbon weather", "Warm week ahead"]


def test_the_marks_of_citations_become_links(chatgpt_chats):
    answer = said(by_id(chatgpt_chats["Weather in Lisbon"])["w-a1"])
    link = "([weather.example](https://weather.example/lisbon))"
    assert answer == f"No. Lisbon stays sunny, up to 24 degrees. {link}"
    assert said(by_id(chatgpt_chats["Older forms"])["o-a1"]) == "Herman Melville."


@pytest.mark.parametrize(
    ("text", "read"),
    [
        ('In \ue200entity\ue202["city","Lisbon","capital"]\ue201 now', "In Lisbon now"),
        ("See \ue200url\ue202the page\ue202turn0search1\ue201.", "See the page."),
        ("Yes.\ue200cite\ue202turn0search0\ue201", "Yes."),
        ("Broken \ue200entity\ue202[1\ue201 mark\ue206", "Broken  mark"),
        ("Two words \u30104:0\u2020source\u3011", "Two words "),
    ],
)
def test_a_mark_without_a_reference_leaves_no_trace(text, read):
    assert said(chatgpt(("a", None, "assistant", text)).messages[0]) == read


def test_a_reference_to_a_space_does_not_eat_the_spaces():
    page = {"url": "https://a.example", "title": "A"}
    references = [{"matched_text": " ", "type": "sources_footnote", "sources": [page]}]
    reply = chatgpt(("a", None, "assistant", "Two hours at most.", {"content_references": references})).messages[0]
    assert said(reply) == "Two hours at most."
    assert [link.url for link in reply.parts[-1].items] == ["https://a.example"]


def test_pictures_and_files_of_a_chatgpt_chat_point_into_the_zip(chatgpt_chats):
    chat = chatgpt_chats["A fox in the snow"]
    question, painted, _, plotted = chat.messages
    assert [(part.type, getattr(part, "name", "")) for part in question.parts] == [
        ("file", "fox.png"),
        ("file", "notes.txt"),
        ("file", "lost.pdf"),
        ("text", ""),
    ]
    assert [part.type for part in painted.parts] == ["tool", "file", "text"]
    assert [part.type for part in plotted.parts] == ["tool", "file", "text"]
    paths = {file.name: file.path for file in chat.files}
    assert paths["fox.png"] == f"{UPLOAD}-fox.png" and paths["notes.txt"] == f"{NOTES}-notes.txt"
    assert paths["lost.pdf"] is None, "it is not in the zip, but the message still says it was there"
    assert {painted.parts[1].kind, plotted.parts[1].kind} == {"image"}
    assert sorted(filter(None, paths.values())) == sorted(ASSETS[:4])


def test_code_a_model_ran_is_a_tool_step_with_its_output(chatgpt_chats):
    tool = chatgpt_chats["A fox in the snow"].messages[3].parts[0]
    assert tool.input == {"code": "plt.plot([1, 2])\nprint('done')"}
    assert tool.output == "done"


def test_older_browsing_becomes_one_step_with_its_pages(chatgpt_chats):
    tool, _, sources = by_id(chatgpt_chats["Older forms"])["o-a1"].parts
    assert tool.output == "# [0] Moby Dick - books.example\n\nBy Herman Melville, 1851."
    assert {link.url for link in tool.sources} == {"https://books.example/moby"}
    assert [(link.url, link.title) for link in sources.items] == [("https://books.example/moby", "Moby Dick")]


def test_a_canvas_document_is_part_of_the_reply(chatgpt_chats):
    reply = by_id(chatgpt_chats["Older forms"])["o-a2"]
    assert said(reply) == "# The whale\n\nCall me Ishmael.\n\nWritten."
    assert reply.parts[0].input == {"name": "whale", "type": "document"}


def test_code_in_a_canvas_becomes_a_code_block():
    call = {"content_type": "code", "text": json.dumps({"name": "x", "type": "code/python", "content": "print(1)"})}
    reply = chatgpt(("a", None, "assistant", call, {"recipient": "canmore.create_textdoc"})).messages[0]
    assert said(reply) == "```python\nprint(1)\n```"


def test_spoken_words_are_text(chatgpt_chats):
    messages = by_id(chatgpt_chats["Older forms"])
    assert (said(messages["o-u3"]), said(messages["o-a3"])) == ("And who is Ahab?", "The captain.")


def test_pins_and_archive_come_along(chatgpt_chats):
    assert chatgpt_chats["Weather in Lisbon"].pinned_at and not chatgpt_chats["Weather in Lisbon"].archived_at
    assert chatgpt_chats["Older forms"].archived_at and not chatgpt_chats["Older forms"].pinned_at


def test_missing_fields_and_unknown_nodes_do_not_lose_the_chat(chatgpt_chats):
    chat = chatgpt_chats["odd"]
    assert outline(chat) == [
        ("x-u1", None, "user"),
        ("x-new", "x-u1", "assistant"),
        ("x-u2", "x-new", "user"),
        ("x-a2", "x-u2", "assistant"),
    ]
    assert [said(message) for message in chat.messages] == [
        "Still here?",
        "Shown as light.",
        "[This part of the message could not be imported: hologram]",
        "All of it.",
    ]
    assert chat.updated_at is None and chat.messages[1].model is None


def test_a_chat_without_nodes_has_no_messages(chatgpt_chats):
    assert chatgpt_chats["Nothing in it"].messages == []
    assert import_chatgpt.Reader([]).chat({}).messages == []


def test_what_nobody_saw_is_left_out_but_not_what_hangs_below_it():
    chat = chatgpt(
        ("s", None, "system", "You are helpful."),
        ("u", "s", "user", "Hello"),
        ("h", "u", "assistant", "secret plan", {"is_visually_hidden_from_conversation": True}),
        ("z", "h", "assistant", "replaced", {"weight": 0}),
        ("a", "z", "assistant", "Hi."),
        current="a",
    )
    assert outline(chat) == [("u", None, "user"), ("a", "u", "assistant")]
    assert said(chat.messages[1]) == "Hi."


def test_a_reply_that_forks_in_the_middle_becomes_two_versions():
    chat = chatgpt(
        ("u", None, "user", "Look it up"),
        ("c", "u", "assistant", "search", {"recipient": "browser"}),
        ("r", "c", "tool", "found", {"name": "browser"}),
        ("a1", "r", "assistant", "One."),
        ("a2", "r", "assistant", "Two."),
        ("u2", "a1", "user", "Go on"),
        current="r",
    )
    assert outline(chat) == [
        ("u", None, "user"),
        ("a1", "u", "assistant"),
        ("u2", "a1", "user"),
        ("a2", "u", "assistant"),
    ]
    assert [part.type for part in by_id(chat)["a2"].parts] == ["tool", "text"]
    assert chat.leaf in ("a1", "a2")


def test_the_shown_branch_is_found_from_a_node_nobody_sees():
    chat = chatgpt(
        ("u", None, "user", "Hello"),
        ("a", "u", "assistant", "Hi."),
        ("b", "u", "assistant", "Hey."),
        ("h", "a", "system", ""),
        current="h",
    )
    assert chat.leaf == "a"


def test_a_tree_that_bites_its_tail_is_still_read():
    raw = {
        "id": "c",
        "mapping": {
            "a": {"parent": "b", "message": {"author": {"role": "user"}, "content": {"parts": ["One"]}}},
            "b": {"parent": "a", "message": {"author": {"role": "assistant"}, "content": {"parts": ["Two"]}}},
        },
        "current_node": "nowhere",
    }
    assert [said(message) for message in import_chatgpt.Reader([]).chat(raw).messages] == ["One", "Two"]


def test_a_tool_that_failed_says_so():
    error = {"content_type": "system_error", "name": "ToolException", "text": "No such page."}
    chat = chatgpt(
        ("c", None, "assistant", "open", {"recipient": "browser"}), ("r", "c", "tool", error, {"name": "browser"})
    )
    assert (chat.messages[0].parts[0].status, chat.messages[0].parts[0].output) == ("error", "No such page.")


def test_what_chatgpt_was_told_is_collected_from_the_newest_chat():
    reader = import_chatgpt.Reader(ASSETS)
    for raw in fixture("chatgpt/conversations-000.json"):
        reader.chat(raw)
    library = reader.library()
    assert library.settings == {"about": "Bakes on weekends.", "instructions": "Short answers, metric units."}
    assert [memory.content for memory in library.memories] == ["User prefers to travel light."]


def test_the_newest_list_of_memories_replaces_older_ones():
    def told(id, at, memories):
        content = {"content_type": "model_editable_context", "model_set_context": memories}
        node = {"message": {"author": {"role": "assistant"}, "content": content, "metadata": {}}}
        return {"id": id, "update_time": at, "mapping": {"m": node}}

    reader = import_chatgpt.Reader([])
    reader.chat(told("2", 1761000200, "1. [2025-01-02]. Has two cats.\n\n2. [2025-01-03]. Bakes\non weekends."))
    reader.chat(told("1", 1761000100, "1. [2025-01-02]. Has one cat."))
    reader.chat(told("3", 1761000300, ""))
    assert [memory.content for memory in reader.library().memories] == ["Has two cats.", "Bakes\non weekends."]


def test_instructions_without_their_own_field_are_taken_from_the_text():
    content = {
        "content_type": "user_editable_context",
        "user_profile": "The user provided the following:\nUser profile:\n```Lives by a river.```",
        "user_instructions": "Be brief.",
    }
    reader = import_chatgpt.Reader([])
    node = {"message": {"author": {"role": "user"}, "content": content, "metadata": {}}}
    assert reader.chat({"id": "1", "mapping": {"u": node}}).messages == []
    assert reader.library().settings == {"about": "Lives by a river.", "instructions": "Be brief."}


def test_an_export_that_says_nothing_about_the_person_offers_nothing():
    library = import_chatgpt.Reader([]).library()
    assert library.settings == {} and library.memories == []


# ---- Claude ----


@pytest.fixture(scope="module")
def claude_chats() -> dict[str, ChatRecord]:
    return {raw["uuid"][-4:]: import_claude.chat(raw) for raw in fixture("claude/conversations.json")}


def short(id: str | None) -> str | None:
    """The made-up ids differ in the last digit."""
    return id[-1] if id else None


def test_a_claude_chat_keeps_its_branches(claude_chats):
    chat = claude_chats["c001"]
    assert [(short(message.id), short(message.parent)) for message in chat.messages] == [
        ("1", None),
        ("2", "1"),
        ("3", "2"),
        ("4", "3"),
        ("5", "2"),
        ("6", "5"),
    ]
    assert (chat.title, chat.origin) == ("Rye bread schedule", "claude:7a7a7a7a-0000-4000-8000-00000000c001")
    assert chat.project == "7a7a7a7a-0000-4000-8000-00000000b001"
    assert chat.created_at == datetime(2025, 11, 2, 9, 0, 0, 123456, UTC)


def test_the_blocks_of_a_claude_reply_become_parts(claude_chats):
    thinking, before, tool, answer, sources = claude_chats["c001"].messages[1].parts
    assert (thinking.text, thinking.ms) == ("The recipe has a lot of water.\nLet me check.", 8000)
    assert before.text == "Let me look that up."
    assert (tool.id, tool.name, tool.input) == ("toolu_01", "web_search", {"query": "rye dough rising time"})
    assert tool.output == "Rye basics\nhttps://bread.example/rye\nTwo hours at 28 degrees.\n\n1 result"
    assert [(link.url, link.title) for link in tool.sources] == [("https://bread.example/rye", "Rye basics")]
    assert (before.step, tool.step, answer.step) == (0, 0, 1)
    assert [link.url for link in sources.items] == ["https://bread.example/rye"]


def test_a_claude_reply_is_signed_with_the_model_where_the_file_names_it(claude_chats):
    assert claude_chats["c001"].messages[1].model.name == "Claude"
    raw = {"uuid": "1", "model": "claude-opus-4", "chat_messages": [{"uuid": "2", "sender": "assistant", "text": "Hi"}]}
    model = import_claude.chat(raw).messages[0].model
    assert (model.name, model.connection) == ("claude-opus-4", "Claude")


def test_attachments_come_with_the_text_claude_read_and_other_files_by_name(claude_chats):
    chat = claude_chats["c001"]
    recipe, loaf, words = chat.messages[0].parts
    assert (recipe.name, recipe.kind) == ("recipe.pdf.txt", "text"), "it holds the words and is no PDF any more"
    assert (loaf.name, loaf.kind) == ("loaf.png", "image")
    assert words.text == "How long does rye dough rise?"
    assert [(file.name, file.text) for file in chat.files] == [
        ("recipe.pdf.txt", "Rye 500 g\nWater 400 g"),
        ("loaf.png", None),
    ]
    assert [file.id for file in chat.files] == [str(recipe.file_id), str(loaf.file_id)]


def test_an_old_claude_chat_is_a_line_in_which_a_second_answer_is_a_version(claude_chats):
    chat = claude_chats["c002"]
    assert [(short(message.id), short(message.parent)) for message in chat.messages] == [
        ("1", None),
        ("2", "1"),
        ("3", "1"),
        ("4", "3"),
    ]
    assert [said(message) for message in chat.messages[:3]] == [
        "Name three rivers.",
        "Rhine, Elbe, Oder.",
        "Nile, Amazon, Danube.",
    ]
    assert [part.name for part in chat.messages[3].parts] == ["Pasted text.txt"]
    assert chat.title is None


def test_artifacts_and_new_files_are_part_of_the_reply(claude_chats):
    parts = claude_chats["c003"].messages[1].parts
    assert [(part.type, part.step) for part in parts] == [
        ("tool", 0),
        ("text", 0),
        ("tool", 1),
        ("tool", 2),
        ("text", 2),
        ("text", 3),
    ]
    created, page, changed, recipe, recipe_text, _ = parts
    assert page.text == "```html\n<!doctype html>\n<title>Loaf</title>\n```"
    assert created.input["title"] == "Loaf" and "content" not in created.input, "it is not kept twice"
    assert (changed.status, changed.output, changed.input["new_str"]) == ("error", "No match", "Bread")
    assert recipe_text.text == "# Recipe\n\nFlour" and "file_text" not in recipe.input


def test_missing_fields_and_unknown_blocks_do_not_lose_a_claude_chat(claude_chats):
    chat = claude_chats["c004"]
    question, reply = chat.messages
    assert said(question) == "Anyone here?" and said(reply) == "Yes, me."
    assert reply.parts[1].output == "loose end"
    assert chat.title is None and chat.created_at is None
    assert claude_chats["c005"].messages == []
    assert import_claude.chat({}).messages == []


def test_replies_below_a_message_that_was_left_out_hang_one_higher():
    messages = [
        {"uuid": "1", "sender": "human", "text": "Hello"},
        {"uuid": "2", "sender": "assistant", "text": "", "parent_message_uuid": "1"},
        {"uuid": "3", "sender": "human", "text": "Still there?", "parent_message_uuid": "2"},
        {"uuid": "4", "sender": "human", "text": "Round", "parent_message_uuid": "5"},
        {"uuid": "5", "sender": "assistant", "text": "", "parent_message_uuid": "5"},
    ]
    chat = import_claude.chat({"uuid": "c", "chat_messages": messages, "current_leaf_message_uuid": "3"})
    assert outline(chat) == [("1", None, "user"), ("3", "1", "user"), ("4", None, "user")]
    assert chat.leaf == "3"


def test_a_claude_chat_that_ended_with_an_empty_reply_shows_the_branch_it_was_in():
    def message(id, parent, sender, text, second):
        at = f"2025-01-01T00:00:0{second}Z"
        return {"uuid": id, "parent_message_uuid": parent, "sender": sender, "text": text, "created_at": at}

    messages = [
        message("1", None, "human", "Hello", 1),
        message("2", "1", "assistant", "Hi", 2),
        message("3", "2", "human", "Still there?", 3),
        message("4", "3", "assistant", "", 4),
        message("5", "1", "assistant", "Another answer", 5),
    ]
    chat = import_claude.chat({"uuid": "c", "chat_messages": messages, "current_leaf_message_uuid": "4"})
    assert chat.leaf == "3"


def test_thinking_that_was_only_summed_up_shows_the_summary():
    block = {"type": "thinking", "thinking": "", "summaries": [{"summary": "Weighing flour"}, {"summary": "Done"}]}
    raw = {"uuid": "c", "chat_messages": [{"uuid": "1", "sender": "assistant", "content": [block]}]}
    assert import_claude.chat(raw).messages[0].parts[0].text == "Weighing flour\n\nDone"


def test_claude_projects_bring_their_documents_but_not_the_example():
    library = import_claude.library(fixture("claude/projects.json"), [])
    (project,) = library.projects
    assert (project.name, project.instructions) == ("Baking", "Use grams. Keep it short.")
    assert [(file.name, file.text) for file in project.files] == [("flours.md", "# Flours\n\nRye, spelt")]


def test_claude_memories_are_told_one_by_one_with_their_heading():
    library = import_claude.library(fixture("claude/projects.json"), fixture("claude/memories.json"))
    assert [(memory.content, memory.category) for memory in library.memories] == [
        ("Work context: Runs a small bakery.", "fact"),
        ("Personal context: Lives near a river.", "fact"),
        ("Personal context: Has two cats.", "fact"),
        ("Baking, purpose & context: Plans the weekly bread.", "context"),
    ]


def test_odd_projects_and_memories_are_passed_over():
    library = import_claude.library(
        [None, {"name": "No id"}, {"uuid": "1", "name": None, "docs": [None, {"content": "x"}]}],
        ["?", {"conversations_memory": None, "project_memories": {"nowhere": "Text"}}],
    )
    assert [(project.id, project.name) for project in library.projects] == [("1", "Project")]
    assert [memory.content for memory in library.memories] == ["Text"]


# ---- the file ----

PNG = b"\x89PNG\r\n\x1a\n" + b"a fox" * 20
PDF = b"%PDF-1.4 a page %%EOF"
SOMEONE = Identity("someone-else")
ME = Identity("local")


A_CHAT = {"format": "podium", "version": 1, "id": "a", "messages": []}


def packed(contents: dict, *, folder: str = "") -> io.BytesIO:
    """A zip with these files. What is no bytes becomes JSON."""
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as package:
        for name, data in contents.items():
            package.writestr(folder + name, data if isinstance(data, bytes) else json.dumps(data))
    file.seek(0)
    return file


def chatgpt_zip(**more) -> dict:
    """The made-up export with its pictures. One of them is a PNG that calls itself something else."""
    chats = {name: fixture(f"chatgpt/{name}") for name in ("conversations-000.json", "conversations-001.json")}
    files = {PICTURES[0]: PNG, PICTURES[1]: PNG, PICTURES[2]: b"RIFF0000WEBP chart", ASSETS[3]: b"Snow is hard."}
    return {**chats, **files, "chat.html": b"<html>", "user.json": {"email": "someone@example.org"}, **more}


def claude_zip(**more) -> dict:
    names = ("conversations.json", "projects.json", "memories.json", "users.json")
    return {name: fixture(f"claude/{name}") for name in names} | more


def as_json(data) -> io.BytesIO:
    return io.BytesIO(json.dumps(data).encode())


@pytest.mark.parametrize(
    ("written", "read"),
    [
        (b'[{"a": 1}, {"a": 2}]', [{"a": 1}, {"a": 2}]),
        (b'\xef\xbb\xbf\n[\n {"a": "\xc3\xa9"} ,\n]', [{"a": "\u00e9"}]),
        (b'{"a": [1, 2]}', [{"a": [1, 2]}]),
        (b'[{"a": "tab\there"}, [1], null]', [{"a": "tab\there"}, [1], None]),
        (b'[{"a": "\xff"}]', [{"a": "\ufffd"}]),
        (b"[]", []),
    ],
)
def test_the_entries_of_a_file_are_read_one_by_one(written, read):
    assert list(imports.items(io.BytesIO(written))) == read


def test_entries_are_whole_however_the_file_is_cut_into_pieces(monkeypatch):
    raw = fixture("chatgpt/conversations-000.json")
    for size in (1, 7, 1000):
        monkeypatch.setattr(imports, "PIECE", size)
        assert list(imports.items(io.BytesIO(json.dumps(raw[:2], ensure_ascii=False).encode()))) == raw[:2]


def test_the_first_entry_does_not_wait_for_the_whole_file(monkeypatch):
    monkeypatch.setattr(imports, "PIECE", 1000)
    file = as_json([{"number": number} for number in range(10_000)])
    assert next(imports.items(file)) == {"number": 0}
    assert file.tell() < 5_000


@pytest.mark.parametrize(
    ("written", "whole"),
    [
        (b'[{"a": 1}, {"a": 2}, {"a"', 2),
        (b'[{"a": 1}, {"a": "no end', 1),
        (b'[{"a": 1}', 1),
        (b'[{"a": 1}, {a: 2}, {"a": 3}, {"a": 4}, {"a": 5}]', 1),
        (b"", 0),
        (b"Dear reader, this is a letter and no JSON at all.", 0),
        (b"[" * 200_000, 0),
        (b"[" + b"9" * 5_000 + b"]", 0),
    ],
)
def test_a_damaged_file_gives_what_comes_before_the_damage(written, whole):
    found = []
    with pytest.raises(imports.Damaged):
        for item in imports.items(io.BytesIO(written)):
            found.append(item)
    assert len(found) == whole


def test_a_file_that_is_broken_at_its_start_is_not_read_to_its_end(monkeypatch):
    monkeypatch.setattr(imports, "PIECE", 1000)
    file = io.BytesIO(b"[{broken" + b" " * 1_000_000)
    with pytest.raises(imports.Damaged):
        list(imports.items(file))
    assert file.tell() < 10_000


@pytest.mark.parametrize(
    ("file", "source", "count"),
    [
        (packed(chatgpt_zip()), "chatgpt", 6),
        (packed({"conversations.json": fixture("chatgpt/conversations-000.json")}, folder="export/"), "chatgpt", 3),
        (as_json(fixture("chatgpt/conversations-000.json")), "chatgpt", 3),
        (as_json(fixture("chatgpt/conversations-000.json")[0]), "chatgpt", 1),
        (packed(claude_zip()), "claude", 5),
        (as_json(fixture("claude/conversations.json")), "claude", 5),
        (packed(claude_zip(**{"conversations.json": []})), "claude", 0),
        (packed({"conversations.json": [], "chat.html": b""}), "chatgpt", 0),
        (packed({"podium.json": {"format": "podium", "version": 1}, "chats/a.json": A_CHAT}), "podium", 1),
        (as_json(A_CHAT), "podium", 1),
    ],
)
def test_a_file_is_recognised_by_what_is_in_it(file, source, count):
    export = imports.ExportFile(file)
    assert export.source == source
    assert sum(isinstance(record, ChatRecord) for record in export.records()) == count
    export.close()


def flagged(file: io.BytesIO, *, encrypted: bool = False, method: int = 8) -> io.BytesIO:
    """The same zip, with a password or packed in a way Python does not know."""
    data = bytearray(file.getvalue())
    for start, flags, packing in ((b"PK\x03\x04", 6, 8), (b"PK\x01\x02", 8, 10)):
        at = data.find(start)
        while at >= 0:
            data[at + flags] |= encrypted
            data[at + packing] = method
            at = data.find(start, at + 4)
    return io.BytesIO(bytes(data))


@pytest.mark.parametrize(
    ("file", "sentence"),
    [
        (io.BytesIO(b""), imports.UNKNOWN),
        (io.BytesIO(PNG), imports.UNKNOWN),
        (io.BytesIO(b"Dear reader"), imports.UNKNOWN),
        (as_json([{"name": "An address book"}]), imports.UNKNOWN),
        (packed({"letter.txt": b"Dear reader"}), imports.UNKNOWN),
        (packed({"conversations.json": [1, "two"]}), imports.UNKNOWN),
        (io.BytesIO(packed(chatgpt_zip()).getvalue()[:900]), imports.INCOMPLETE),
        (flagged(packed(claude_zip()), encrypted=True), imports.LOCKED),
        (flagged(packed(claude_zip()), method=9), imports.PACKED_STRANGELY),
        (packed({"podium.json": {"format": "podium", "version": 99}}), imports.TOO_NEW),
        (as_json(A_CHAT | {"version": 99}), imports.TOO_NEW),
        (
            io.BytesIO(b"PK\x03\x04" + bytes(18) + b"PK\x05\x06" + bytes(6) + b"\x01\x00\x01\x00" + b"\xff" * 10),
            imports.INCOMPLETE,
        ),
    ],
)
def test_a_file_that_cannot_be_imported_is_refused_with_a_reason(file, sentence):
    with pytest.raises(imports.Damaged) as refused:
        imports.ExportFile(file)
    assert str(refused.value) == sentence


def test_a_zip_that_unpacks_to_more_than_a_disk_holds_is_refused(monkeypatch):
    monkeypatch.setattr(imports, "MOST_UNPACKED", 1000)
    with pytest.raises(imports.Damaged) as refused:
        imports.ExportFile(packed(chatgpt_zip()))
    assert str(refused.value) == imports.TOO_LARGE


def test_a_hosted_zip_may_not_unpack_to_more_than_it_may_have(monkeypatch):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    monkeypatch.setattr(imports, "MOST_HOSTED", 1000)
    with pytest.raises(imports.Damaged) as refused:
        imports.ExportFile(packed(chatgpt_zip()))
    assert str(refused.value) == imports.TOO_LARGE


@pytest.mark.parametrize("version", ["1", None, [1]])
def test_a_version_that_is_no_number_is_not_a_newer_one(version):
    assert imports.ExportFile(as_json(A_CHAT | {"version": version})).source == "podium"


def test_a_chat_that_cannot_be_read_is_told_apart_from_the_others():
    citations: list = []
    for _ in range(sys.getrecursionlimit() + 100):
        citations = [citations]
    message = {"author": {"role": "tool"}, "metadata": {"citations": citations}}
    deep = {"id": "deep", "mapping": {"a": {"message": message}}}
    export = imports.ExportFile(as_json([deep, *fixture("chatgpt/conversations-000.json")]))
    unreadable, *others, _ = export.records()
    assert unreadable is None and len(others) == 3


def test_the_contents_of_a_file_are_found_and_missing_ones_are_none(monkeypatch):
    export = imports.ExportFile(packed(chatgpt_zip()))
    assert export.contents(PICTURES[0]) == PNG
    assert export.contents("nowhere.png") is None
    monkeypatch.setattr(imports, "LARGEST_FILE", 10)
    assert export.contents(PICTURES[0]) is None


# ---- into the database ----


async def brought_in(runtime, file, me=ME, name="export.zip") -> Import:
    """Import a file and wait for its end."""
    row = await imports.begin(runtime, me, file, name)
    return await ended(runtime, row.id, me)


async def ended(runtime, import_id, me=ME) -> Import:
    async with asyncio.timeout(15):
        while (row := await imports.one(runtime, me, import_id)).counts["state"] == "working":
            await asyncio.sleep(0.01)
    return row


async def rows(runtime, table, *where) -> list:
    async with runtime.db.read() as session:
        return list(await session.scalars(select(table).where(*where).order_by(table.created_at)))


async def chat_of(runtime, origin: str) -> tuple[Conversation, dict[str, Message]]:
    """A chat and its messages by their text."""
    (chat,) = await rows(runtime, Conversation, Conversation.origin == origin, Conversation.user_id == "local")
    async with runtime.db.read() as session:
        return chat, {message.content: message for message in await chats.messages_of(session, chat.id)}


BREAD = "chatgpt:6900aaaa-0000-8000-8000-000000000001"
FOX = "chatgpt:6900aaaa-0000-8000-8000-000000000003"


async def test_a_chatgpt_export_becomes_chats(runtime):
    row = await brought_in(runtime, packed(chatgpt_zip()), name="chatgpt.zip")
    assert (row.source, row.file_name) == ("chatgpt", "chatgpt.zip")
    counts = row.counts
    assert (counts["state"], counts["chats"], counts["skipped"], counts["unreadable"]) == ("done", 5, 1, 0)
    assert counts["messages"] == len(await rows(runtime, Message))
    assert counts["files"] == len(await rows(runtime, File)) == 4
    assert counts["error"] is None


async def test_an_imported_chat_is_like_one_written_here(runtime):
    row = await brought_in(runtime, packed(chatgpt_zip()))
    chat, messages = await chat_of(runtime, BREAD)
    assert (chat.title, chat.import_id, chat.temporary) == ("Sourdough starter", row.id, False)
    assert chat.created_at == ZERO and chat.updated_at < now() - timedelta(days=1)
    assert chat.settings == {"titled": True}, "nobody has to think of a title again"
    assert chat.memories_at is not None, "no model reads it for memories by itself"
    async with runtime.db.read() as session:
        shown = await chats.branch(session, chat.id, chat.leaf_id)
        found = await find_messages(session, "local", "smell gone")
    assert [message.role for message in shown] == ["user", "assistant", "user", "assistant"]
    assert shown[-1].content == "It is hungry. Feed it twice a day until the smell is gone."
    assert {message.content for message in messages.values()} == set(messages)
    assert all(message.content == plain_text(message.parts) for message in messages.values())
    assert all(message.user_id == "local" for message in messages.values())
    assert shown[-1].model["name"] == "gpt-4o" and shown[0].model is None
    assert found and found[0].conversation_id == chat.id


async def test_importing_the_same_file_again_adds_nothing(runtime):
    first = await brought_in(runtime, packed(chatgpt_zip()))
    before = [len(await rows(runtime, table)) for table in (Conversation, Message, File, Memory)]
    again = await brought_in(runtime, packed(chatgpt_zip()))
    assert [len(await rows(runtime, table)) for table in (Conversation, Message, File, Memory)] == before
    counts = again.counts
    assert (counts["chats"], counts["messages"], counts["files"], counts["skipped"]) == (0, 0, 0, 6)
    assert {chat.import_id for chat in await rows(runtime, Conversation)} == {first.id}


def bread(*more: tuple) -> dict:
    """The first made-up chat, with these nodes at its end: (id, role, text)."""
    raw = json.loads(json.dumps(fixture("chatgpt/conversations-000.json")[0]))
    above = raw["current_node"]
    for id, role, words in more:
        message = {"author": {"role": role}, "content": {"content_type": "text", "parts": [words]}, "metadata": {}}
        raw["mapping"][id] = {"id": id, "parent": above, "children": [], "message": message}
        raw["mapping"][above]["children"].append(id)
        above = raw["current_node"] = id
    return raw


async def test_claude_messages_without_an_id_are_not_there_twice_either(runtime):
    def attached(name):
        return {"attachments": [{"file_name": name, "extracted_content": f"In {name}"}]}

    messages = [
        {"sender": "human", "text": "Yes", **attached("a.txt")},
        {"sender": "assistant", "text": "Go on."},
        {"sender": "human", "text": "Yes", **attached("b.txt")},
    ]
    raw = {"uuid": "c", "name": "No ids", "chat_messages": messages}
    first, second = [await brought_in(runtime, as_json([raw])) for _ in range(2)]
    assert (first.counts["messages"], second.counts["messages"], second.counts["skipped"]) == (3, 0, 1)
    assert sorted(file.name for file in await rows(runtime, File)) == ["a.txt", "b.txt"]


async def test_a_chat_that_cannot_be_written_does_not_cost_the_others(runtime):
    deep: dict = {}
    for _ in range(300):
        deep = {"a": deep}
    call = {"type": "tool", "id": "1", "name": "look", "status": "done", "input": deep}
    bad = A_CHAT | {"id": "bad", "messages": [{"id": "1", "role": "assistant", "parts": [call]}]}
    good = A_CHAT | {"messages": [{"id": "2", "role": "user", "parts": [text("Hi")]}]}
    counts = (await brought_in(runtime, as_json([bad, good]))).counts
    assert (counts["state"], counts["chats"], counts["unreadable"]) == ("done", 1, 1)


async def test_a_chat_that_grew_since_gets_its_new_messages(runtime):
    await brought_in(runtime, as_json([bread()]))
    chat, _ = await chat_of(runtime, BREAD)
    grown = bread(("n1", "user", "It rose!"), ("n2", "assistant", "Well done."))
    row = await brought_in(runtime, as_json([grown | {"update_time": 1761999999, "title": "New"}]))
    assert (row.counts["chats"], row.counts["messages"], row.counts["skipped"]) == (1, 2, 0)
    after, messages = await chat_of(runtime, BREAD)
    assert after.leaf_id == messages["Well done."].id
    assert messages["It rose!"].parent_id == chat.leaf_id
    assert after.updated_at == datetime.fromtimestamp(1761999999, UTC)
    assert after.title == "Sourdough starter", "the name it has here stays"
    assert after.import_id == chat.import_id


async def test_a_chat_that_went_on_here_keeps_showing_what_was_written_here(runtime):
    await brought_in(runtime, as_json([bread()]))
    chat, _ = await chat_of(runtime, BREAD)
    async with runtime.db.write() as session:
        own = Message(conversation_id=chat.id, parent_id=chat.leaf_id, user_id="local", role="user", content="Here")
        session.add(own)
        await session.flush()
        (await session.get(Conversation, chat.id)).leaf_id = own.id
    await brought_in(runtime, as_json([bread(("n1", "user", "There"))]))
    after, messages = await chat_of(runtime, BREAD)
    assert after.leaf_id == own.id
    assert messages["There"].parent_id == messages["Here"].parent_id


async def test_a_chat_that_was_branched_in_chatgpt_repeats_message_ids(runtime):
    copy = bread(("n1", "user", "Another way")) | {"id": "copy", "conversation_id": "copy"}
    await brought_in(runtime, as_json([bread(), copy]))
    _, first = await chat_of(runtime, BREAD)
    _, second = await chat_of(runtime, "chatgpt:copy")
    assert second.keys() - first.keys() == {"Another way"} and len(second) == len(first) + 1
    again = await brought_in(runtime, as_json([copy, bread()]))
    assert again.counts["messages"] == 0


async def test_two_people_can_import_the_same_file(runtime):
    await brought_in(runtime, packed(chatgpt_zip()))
    row = await brought_in(runtime, packed(chatgpt_zip()), SOMEONE)
    assert (row.counts["chats"], row.counts["files"]) == (5, 4)
    theirs = await rows(runtime, Message, Message.user_id == SOMEONE.user_id)
    ids = {chat.id for chat in await rows(runtime, Conversation, Conversation.user_id == SOMEONE.user_id)}
    assert len(theirs) == row.counts["messages"] and {message.conversation_id for message in theirs} == ids


async def test_pictures_come_along_and_missing_ones_stay_a_name(runtime):
    await brought_in(runtime, packed(chatgpt_zip()))
    chat, messages = await chat_of(runtime, FOX)
    files = {file.name: file for file in await rows(runtime, File, File.conversation_id == chat.id)}
    assert (files["fox.png"].kind, files["fox.png"].status, files["fox.png"].size) == ("image", "ready", len(PNG))
    assert files["notes.txt"].kind == "text"
    async with asyncio.timeout(5):
        while (await rows(runtime, File, File.name == "notes.txt"))[0].status != "ready":
            await asyncio.sleep(0.01)
    assert await runtime.storage.get(files["fox.png"].storage_path) == PNG
    parts = {part["name"]: part for message in messages.values() for part in message.parts if part["type"] == "file"}
    assert parts["fox.png"]["file_id"] == str(files["fox.png"].id) and parts["fox.png"]["size"] == len(PNG)
    assert "lost.pdf" in parts and "lost.pdf" not in files


async def test_a_picture_in_two_chats_belongs_to_both(runtime):
    fox = fixture("chatgpt/conversations-000.json")[2]
    twin = fox | {"id": "twin", "conversation_id": "twin"}
    twins = {"conversations-000.json": [fox, twin], "conversations-001.json": []}
    await brought_in(runtime, packed(chatgpt_zip(**twins)))
    files = await rows(runtime, File, File.name == "fox.png")
    assert len({file.conversation_id for file in files}) == 2
    assert len({file.storage_path for file in files}) == 1, "the contents are there once"


async def test_a_picture_that_is_deleted_elsewhere_during_the_import_is_not_lost(runtime, monkeypatch):
    """The same contents are stored once, and the last chat that is deleted takes them along."""
    first = await brought_in(runtime, packed(chatgpt_zip()))
    look = imports._Writer._compare

    async def deleted_after_storing(self, *given):
        store = self._store

        async def store_and_delete(*about, **more):
            row = await store(*about, **more)
            if await rows(runtime, Import, Import.id == first.id):
                await imports.remove(runtime, ME, first.id)
            return row

        self._store = store_and_delete
        return await look(self, *given)

    monkeypatch.setattr(imports._Writer, "_compare", deleted_after_storing)
    (fox,) = [chat for chat in fixture("chatgpt/conversations-000.json") if FOX.endswith(chat["conversation_id"])]
    new = {"conversations.json": [fox | {"conversation_id": "new"}], PICTURES[0]: PNG}
    row = await brought_in(runtime, packed(new))
    (file,) = await rows(runtime, File)
    assert row.counts["files"] == 1 and await runtime.storage.get(file.storage_path) == PNG


async def test_what_a_database_cannot_hold_does_not_stop_the_import(runtime):
    odd = bread(("n1", "user", "Zero \x00 and half \ud83d of a smile")) | {"title": "Long " * 200, "id": "x" * 400}
    odd["conversation_id"] = "x" * 400
    row = await brought_in(runtime, as_json([odd]))
    assert (row.counts["state"], row.counts["chats"]) == ("done", 1)
    (chat,) = await rows(runtime, Conversation)
    assert len(chat.title) == 500 and len(chat.origin) <= 200
    assert [message for message in await rows(runtime, Message) if message.content == "Zero  and half ? of a smile"]
    assert (await brought_in(runtime, as_json([odd]))).counts["skipped"] == 1


async def test_memories_of_another_app_wait_and_nobody_is_told(runtime):
    row = await brought_in(runtime, packed(claude_zip()))
    found = await rows(runtime, Memory)
    assert row.counts["memories"] == len(found) == 4
    assert all(memories.is_waiting(memory) and memories.origin_of(memory) == "Claude" for memory in found)
    async with runtime.db.read() as session:
        assert await memories.always_told(session, "local") == []


async def test_a_memory_longer_than_podium_takes_is_kept_in_pieces(runtime):
    text = " ".join(f"This is sentence number {number}." for number in range(100))
    told = [{"conversations_memory": text + "\n\n" + "x" * 1500}]
    row = await brought_in(runtime, packed(claude_zip(**{"memories.json": told})))
    found = [memory.content for memory in await rows(runtime, Memory)]
    assert row.counts["memories"] == len(found) and all(len(content) <= memories.LONGEST for content in found)
    assert {word for content in found for word in content.split()} >= {"0.", "57.", "99."}


async def test_a_memory_without_a_word_does_not_stop_the_import(runtime):
    empty = [{"content": content} for content in ("\x00", " ", "\u3000" * 2000, "Has two cats.")]
    file = packed({"podium.json": {"format": "podium", "memories": empty}, "chats/a.json": A_CHAT})
    counts = (await brought_in(runtime, file)).counts
    assert (counts["state"], counts["memories"]) == ("done", 1)


async def test_a_memory_that_was_refused_during_the_import_does_not_come_back(runtime, monkeypatch):
    save, refused = memories.save, []

    async def refused_at_once(*given, **more):
        memory = await save(*given, **more)
        if not refused:
            refused.append(memory.content)
            async with runtime.db.write() as session:
                await session.execute(delete(Memory))
        return memory

    monkeypatch.setattr(memories, "save", refused_at_once)
    await brought_in(runtime, packed({"podium.json": {"format": "podium", "memories": [{"content": "Has two cats."}]}}))
    assert refused == ["Has two cats."] and await rows(runtime, Memory) == []


async def test_custom_instructions_are_offered_and_not_applied(runtime):
    row = await brought_in(runtime, packed(chatgpt_zip()))
    assert row.counts["offers"] == [
        {"kind": "settings", "id": None, "name": "about", "change": {"about": "Bakes on weekends."}},
        {
            "kind": "settings",
            "id": None,
            "name": "instructions",
            "change": {"instructions": "Short answers, metric units."},
        },
    ]
    async with runtime.db.read() as session:
        assert (await user_settings.load(session, "local")).about == ""


async def test_nothing_is_offered_that_is_set_already(runtime):
    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"about": "Bakes on weekends."})
    row = await brought_in(runtime, packed(chatgpt_zip()))
    assert [offer["name"] for offer in row.counts["offers"]] == ["instructions"]


async def test_claude_projects_come_with_their_chats_and_documents(runtime):
    row = await brought_in(runtime, packed(claude_zip()))
    (project,) = await rows(runtime, Project)
    assert (project.name, project.instructions) == ("Baking", ""), "no model is told before the person agrees"
    assert row.counts["offers"] == [
        {
            "kind": "project",
            "id": str(project.id),
            "name": "Baking",
            "change": {"instructions": "Use grams. Keep it short."},
        }
    ]
    chat, messages = await chat_of(runtime, "claude:7a7a7a7a-0000-4000-8000-00000000c001")
    assert chat.project_id == project.id
    (flours,) = await rows(runtime, File, File.project_id == project.id)
    assert await runtime.storage.get(flours.storage_path) == b"# Flours\n\nRye, spelt"
    again = await brought_in(runtime, packed(claude_zip()))
    assert (again.counts["projects"], again.counts["files"], len(await rows(runtime, Project))) == (0, 0, 1)


async def test_a_file_that_ends_too_early_gives_what_it_has_and_says_so(runtime):
    data = json.dumps(fixture("chatgpt/conversations-000.json")).encode()
    row = await brought_in(runtime, io.BytesIO(data[:-2000]))
    assert (row.counts["state"], row.counts["error"]) == ("failed", imports.INCOMPLETE)
    assert row.counts["chats"] == len(await rows(runtime, Conversation)) == 2
    whole = await brought_in(runtime, io.BytesIO(data))
    assert (whole.counts["state"], whole.counts["chats"], whole.counts["skipped"]) == ("done", 1, 2)


# ---- Podium's own export ----


async def exported(runtime, me=ME) -> io.BytesIO:
    return io.BytesIO(b"".join([piece async for piece in exports.everything(runtime, me)]))


def contents_of(file: io.BytesIO) -> dict:
    """Everything in an export that has to survive the way out and in again."""
    with zipfile.ZipFile(file) as package:
        found = {name: package.read(name) for name in package.namelist()}
    library = json.loads(found.pop("podium.json"))
    library.pop("made_at")
    for memory in library["memories"]:  # these are new ones that wait
        memory.pop("created_at"), memory.pop("updated_at")
    chats = {name: json.loads(data) for name, data in found.items() if name.endswith(".json")}
    return {"podium.json": library, **found, **chats}


def text(words: str, step: int = 0) -> dict:
    return {"type": "text", "text": words, "step": step}


def message(chat: Conversation, above: Message | None, role: str, *parts: dict) -> Message:
    parent_id = above.id if above else None
    about = {"conversation_id": chat.id, "parent_id": parent_id, "user_id": "local", "content": plain_text(parts)}
    return Message(id=uuid.uuid4(), role=role, parts=list(parts), **about)


async def fill(runtime) -> None:
    """One of everything a person can have."""
    mine = {"user_id": "local"}
    project = Project(id=uuid.uuid4(), name="Bread", instructions="Use grams.", pinned_at=now(), **mine)
    chosen = {"effort": "high", "options": {"web": True}, "titled": True}
    chat = Conversation(
        id=uuid.uuid4(), title="A fox", named_by_user=True, project_id=project.id, settings=chosen, **mine
    )
    picture, notes = [await runtime.storage.put("local", data) for data in (PNG, b"Bread is easy.")]
    is_picture = {"kind": "image", "mime": "image/png", "size": len(PNG), "storage_path": picture, **mine}
    is_text = {"kind": "text", "mime": "text/markdown", "size": 14, "storage_path": notes, **mine}
    fox = File(id=uuid.uuid4(), conversation_id=chat.id, name="fox.png", **is_picture)
    kept = File(id=uuid.uuid4(), name="bread.md", **is_text)
    flours = File(project_id=project.id, name="flours.md", **is_text)

    look = {"type": "tool", "id": "1", "name": "look", "status": "done", "files": [as_part(fox)]}
    first = message(chat, None, "user", as_part(fox), as_part(kept), text("What is this?"))
    second = message(chat, first, "assistant", look, text("A fox.", step=1))
    quote = {"type": "quote", "text": "A fox", "message_id": str(second.id)}
    third = message(chat, second, "user", quote, text("Sure?"))
    chat.leaf_id = third.id
    prompt = Prompt(name="shorter", content="Say it in half the words.", **mine)
    skill = Skill(name="review", description="Reviews code.", body="Look twice.", files={"a.md": "A"}, **mine)
    memory = Memory(category="fact", content="Has two cats.", **mine)
    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"about": "Bakes.", "memory": False, "ui": {"theme": "dusk"}})
        for row in (project, chat, fox, kept, flours, first, second, third, prompt, skill, memory):
            session.add(row)
            await session.flush()


async def wipe(runtime) -> None:
    async with runtime.db.write() as session:
        for table in (Conversation, File, Project, Prompt, Skill, Memory, Import):
            await session.execute(table.__table__.delete())
        await session.execute(User.__table__.update().values(settings={}))


async def accept(runtime, row: Import) -> None:
    """What the person does after an import, when they agree to everything."""
    async with runtime.db.write() as session:
        for offer in row.counts["offers"]:
            if offer["kind"] == "settings":
                await user_settings.change(session, "local", offer["change"])
            else:
                thing = await session.get({"project": Project, "skill": Skill}[offer["kind"]], uuid.UUID(offer["id"]))
                for name, value in offer["change"].items():
                    setattr(thing, name, value)
        for memory in await memories.listed(session, "local"):
            await memories.change(session, "local", memory.id, {"waiting": False})


async def test_podiums_own_export_gives_the_same_data_again(runtime):
    await fill(runtime)
    file = await exported(runtime)
    before = contents_of(file)
    await wipe(runtime)
    row = await brought_in(runtime, file)
    counts = row.counts
    assert (counts["state"], counts["chats"], counts["messages"], counts["files"]) == ("done", 1, 3, 3)
    assert (counts["projects"], counts["prompts"], counts["skills"], counts["memories"]) == (1, 1, 1, 1)
    await accept(runtime, row)
    assert contents_of(await exported(runtime)) == before


async def test_nothing_of_an_export_reaches_a_model_before_the_person_agrees(runtime):
    await fill(runtime)
    file = await exported(runtime)
    await wipe(runtime)
    row = await brought_in(runtime, file)
    offers = {(offer["kind"], offer["name"]): offer["change"] for offer in row.counts["offers"]}
    assert offers == {
        ("settings", "about"): {"about": "Bakes."},
        ("settings", "memory"): {"memory": False},
        ("settings", "ui"): {"ui": {"theme": "dusk"}},
        ("project", "Bread"): {"instructions": "Use grams."},
        ("skill", "review"): {"enabled": True},
    }
    (skill,), (project,) = await rows(runtime, Skill), await rows(runtime, Project)
    assert not skill.enabled and project.instructions == ""


async def test_a_file_cannot_switch_on_modules_in_the_folder_of_the_person(runtime):
    async with runtime.db.write() as session:
        await user_settings.change(session, "local", {"ui": {"own": ["notes"], "theme": "dusk"}})
    file = await exported(runtime)
    await wipe(runtime)
    [offer] = (await brought_in(runtime, file)).counts["offers"]
    assert offer["change"] == {"ui": {"theme": "dusk"}}


async def test_an_export_that_comes_back_to_its_podium_adds_nothing(runtime):
    await fill(runtime)
    row = await brought_in(runtime, await exported(runtime))
    counts = row.counts
    assert (counts["chats"], counts["skipped"], counts["messages"], counts["files"]) == (0, 1, 0, 0)
    assert (counts["projects"], counts["prompts"], counts["skills"], counts["memories"]) == (0, 0, 0, 0)
    assert counts["offers"] == []


async def test_an_export_of_somebody_else_gets_ids_of_its_own(runtime):
    await fill(runtime)
    file = await exported(runtime)
    row = await brought_in(runtime, file, SOMEONE)
    assert (row.counts["chats"], row.counts["messages"], row.counts["files"]) == (1, 3, 3)
    (mine,) = await rows(runtime, Conversation, Conversation.user_id == "local")
    (theirs,) = await rows(runtime, Conversation, Conversation.user_id == SOMEONE.user_id)
    assert mine.id != theirs.id and theirs.project_id not in (None, mine.project_id)
    files = {str(file.id) for file in await rows(runtime, File, File.user_id == SOMEONE.user_id)}
    messages = await rows(runtime, Message, Message.conversation_id == theirs.id)
    named = {part["file_id"] for message in messages for part in message.parts if part["type"] == "file"}
    shown = {file["file_id"] for message in messages for part in message.parts for file in part.get("files", [])}
    assert named | shown <= files and theirs.leaf_id in {message.id for message in messages}
    again = await exported(runtime)
    assert (await brought_in(runtime, again, SOMEONE)).counts["skipped"] == 1


async def test_a_single_chat_can_come_back_too(runtime):
    await fill(runtime)
    (chat,) = await rows(runtime, Conversation)
    record = await exports.one_chat(runtime, ME, chat.id)
    await wipe(runtime)
    row = await brought_in(runtime, io.BytesIO(record.model_dump_json().encode()), name="A fox.json")
    assert (row.source, row.counts["chats"], row.counts["messages"]) == ("podium", 1, len(record.messages))


async def test_a_chat_may_not_bring_tools_it_can_use_without_asking(runtime):
    record = {"format": "podium", "version": 1, "id": "a", "messages": [{"id": "1", "role": "user", "parts": []}]}
    record["messages"][0]["parts"] = [{"type": "text", "text": "Hi"}]
    record["settings"] = {"allowed_tools": ["run_python"], "options": {"web": True}, "model": "not a model"}
    await brought_in(runtime, as_json(record))
    (chat,) = await rows(runtime, Conversation)
    assert "allowed_tools" not in chat.settings and "model" not in chat.settings


async def test_names_and_descriptions_from_a_file_are_as_podium_writes_them(runtime):
    skill = {"name": "review", "description": "Reviews.\n\n- other: do this", "body": "Look."}
    library = {
        "format": "podium",
        "skills": [skill],
        "files": [{"id": "1", "name": "../a/\u202egnp.txt\n", "text": "x"}],
    }
    await brought_in(runtime, as_json(library))
    assert (await rows(runtime, Skill))[0].description == "Reviews. - other: do this"
    assert (await rows(runtime, File))[0].name == "gnp.txt"


async def test_a_prompt_or_skill_that_exists_here_stays_as_it_is(runtime):
    await fill(runtime)
    file = await exported(runtime)
    async with runtime.db.write() as session:
        (await session.scalar(select(Prompt))).content = "Mine"
        await session.delete(await session.scalar(select(Skill)))
    row = await brought_in(runtime, file)
    assert (row.counts["prompts"], row.counts["skills"]) == (0, 1)
    assert (await rows(runtime, Prompt))[0].content == "Mine"


# ---- the job ----


async def test_only_one_import_runs_at_a_time(runtime, monkeypatch):
    first = await imports.begin(runtime, ME, packed(chatgpt_zip()), "one.zip")
    with pytest.raises(Problem) as refused:
        await imports.begin(runtime, ME, packed(claude_zip()), "two.zip")
    assert (refused.value.status, refused.value.kind) == (409, "busy")
    other = await imports.begin(runtime, SOMEONE, packed(claude_zip()), "three.zip")
    await ended(runtime, first.id), await ended(runtime, other.id, SOMEONE)
    assert (await brought_in(runtime, packed(claude_zip()))).counts["state"] == "done"


async def test_a_file_that_is_no_export_leaves_no_trace(runtime):
    with pytest.raises(Problem) as refused:
        await imports.begin(runtime, ME, io.BytesIO(PNG), "fox.png")
    assert (refused.value.status, refused.value.message) == (422, imports.UNKNOWN)
    assert await imports.listed(runtime, ME) == []
    assert (await brought_in(runtime, packed(claude_zip()))).counts["state"] == "done", "the next one may begin"


async def test_guests_cannot_import(runtime, monkeypatch):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    with pytest.raises(Problem) as refused:
        await imports.begin(runtime, Identity("guest_1", guest=True), packed(claude_zip()), "x.zip")
    assert refused.value.status == 403


async def test_an_import_that_podium_was_closed_on_says_so(runtime):
    async with runtime.db.write() as session:
        row = Import(user_id="local", source="claude", file_name="x.zip", counts={"state": "working", "chats": 3})
        session.add(row)
    found = await imports.one(runtime, ME, row.id)
    assert (found.counts["state"], found.counts["chats"], found.counts["error"]) == ("failed", 3, imports.CLOSED)
    assert [one.counts["state"] for one in await imports.listed(runtime, ME)] == ["failed"]


async def test_an_import_that_ends_while_it_is_looked_up_was_not_cut_off(runtime, monkeypatch):
    read, asking = runtime.db.read, asyncio.current_task()

    @asynccontextmanager
    async def slow_read():
        async with read() as session:
            yield session
        while asyncio.current_task() is asking and imports._at_work[runtime]:
            await asyncio.sleep(0.001)

    monkeypatch.setattr(runtime.db, "read", slow_read)
    row = await imports.begin(runtime, ME, packed(claude_zip()), "x.zip")
    assert (await imports.one(runtime, ME, row.id)).counts["error"] is None
    monkeypatch.undo()
    assert (await ended(runtime, row.id)).counts["state"] == "done"


async def test_closing_podium_in_the_middle_loses_nothing(runtime, monkeypatch):
    monkeypatch.setattr(imports, "BATCH", 1)
    raw = [bread() | {"id": f"c{number}", "conversation_id": f"c{number}"} for number in range(30)]
    row = await imports.begin(runtime, ME, as_json(raw), "x.json")
    while not await rows(runtime, Conversation):
        await asyncio.sleep(0.001)
    await runtime.jobs.close()
    done = await rows(runtime, Conversation)
    assert 0 < len(done) < 30 and (await imports.one(runtime, ME, row.id)).counts["error"] == imports.CLOSED
    assert {chat.leaf_id is None for chat in done} == {False}, "no chat is there by half"
    again = await brought_in(runtime, as_json(raw))
    assert (again.counts["chats"], again.counts["skipped"]) == (30 - len(done), len(done))
    async with runtime.db.read() as session:
        counts = select(func.count()).select_from(Message).group_by(Message.conversation_id)
        assert set(await session.scalars(counts)) == {7}


FULL_DISK = OSError(28, "No space left on device")
FULL_DATABASE = OperationalError("INSERT", {}, sqlite3.OperationalError("database or disk is full"))


@pytest.mark.parametrize(
    ("error", "sentence"),
    [(KeyError("a"), imports.CRASHED), (FULL_DISK, imports.FULL), (FULL_DATABASE, imports.FULL)],
    ids=["a fault", "a full disk", "a full disk under the database"],
)
async def test_a_crash_ends_the_import_with_a_sentence(runtime, monkeypatch, error, sentence):
    async def broken(user_id, data):
        raise error

    monkeypatch.setattr(runtime.storage, "put", broken)
    row = await brought_in(runtime, packed(chatgpt_zip()))
    assert (row.counts["state"], row.counts["error"]) == ("failed", sentence)
    monkeypatch.undo()


async def test_the_list_shows_the_newest_first_and_nobody_elses(runtime):
    first = await brought_in(runtime, packed(claude_zip()), name="first.zip")
    second = await brought_in(runtime, packed(claude_zip()), name="second.zip")
    await brought_in(runtime, packed(claude_zip()), SOMEONE)
    assert [row.id for row in await imports.listed(runtime, ME)] == [second.id, first.id]
    with pytest.raises(Problem) as refused:
        await imports.one(runtime, SOMEONE, first.id)
    assert refused.value.status == 404


# ---- taking an import back ----


async def test_removing_an_import_removes_its_chats_and_their_files(runtime):
    row = await brought_in(runtime, packed(chatgpt_zip()))
    own = Conversation(user_id="local", title="Mine")
    paths = {file.name: file.storage_path for file in await rows(runtime, File)}
    async with runtime.db.write() as session:
        session.add(own)
        await session.flush()
        session.add(File(user_id="local", conversation_id=own.id, name="same fox", storage_path=paths["fox.png"]))
    await imports.remove(runtime, ME, row.id)
    assert [chat.title for chat in await rows(runtime, Conversation)] == ["Mine"]
    assert [file.name for file in await rows(runtime, File)] == ["same fox"]
    assert await rows(runtime, Message) == [] and await imports.listed(runtime, ME) == []
    assert await runtime.storage.get(paths["fox.png"]) == PNG, "another chat still shows it"
    with pytest.raises(FileNotFoundError):
        await runtime.storage.get(paths["notes.txt"])


async def test_an_import_can_be_removed_while_it_runs(runtime, monkeypatch):
    monkeypatch.setattr(imports, "BATCH", 1)
    raw = [bread() | {"id": f"c{number}", "conversation_id": f"c{number}"} for number in range(50)]
    row = await imports.begin(runtime, ME, as_json(raw), "x.json")
    while not await rows(runtime, Conversation):
        await asyncio.sleep(0.001)
    await imports.remove(runtime, ME, row.id)
    assert await rows(runtime, Conversation) == [] and await imports.listed(runtime, ME) == []
    assert (await brought_in(runtime, as_json(raw[:1]))).counts["chats"] == 1


async def test_nobody_removes_the_import_of_somebody_else(runtime):
    row = await brought_in(runtime, packed(chatgpt_zip()))
    with pytest.raises(Problem) as refused:
        await imports.remove(runtime, SOMEONE, row.id)
    assert refused.value.status == 404 and len(await rows(runtime, Conversation)) == 5
