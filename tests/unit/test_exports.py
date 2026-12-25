"""Podium's own format, chats as Markdown, and the zip with everything."""

import io
import json
import math
import zipfile
from datetime import UTC, datetime, timedelta
from typing import get_args

import pytest

from app.auth import Identity
from app.db import new_id, now
from app.errors import Problem
from app.models import (
    ApiToken,
    Connection,
    Conversation,
    File,
    McpServer,
    Memory,
    Message,
    Project,
    Prompt,
    Secret,
    SignIn,
    Skill,
)
from app.runs.parts import (
    FilePart,
    Link,
    NoticePart,
    Part,
    QuotePart,
    ReasoningPart,
    SearchPart,
    SkillPart,
    SourcesPart,
    TextPart,
    ToolPart,
)
from app.services import exports, user_settings
from app.services.exports import ChatRecord, FileRecord, MessageRecord, ReplyParts

ME = Identity("local")
NOON = datetime(2025, 10, 20, 12, tzinfo=UTC)


def text(value: str, step: int = 0) -> dict:
    return {"type": "text", "text": value, "step": step}


def reply(*parts, **more) -> MessageRecord:
    return MessageRecord(id="reply", role="assistant", parts=list(parts), **more)


def as_markdown(*messages: MessageRecord, files=(), thinking=False) -> str:
    """The messages follow each other."""
    for number, message in enumerate(messages):
        message.id, message.parent = str(number), str(number - 1) if number else None
    leaf = messages[-1].id if messages else None
    chat = ChatRecord(id="chat", title="Bread", leaf=leaf, messages=list(messages), files=list(files), created_at=NOON)
    return exports.markdown(chat, thinking=thinking)


async def add(runtime, *rows) -> None:
    async with runtime.db.write() as session:
        for row in rows:
            session.add(row)
            await session.flush()


@pytest.fixture
def write(runtime):
    """Puts a chat into the database. Each message is (role, parts), or (role, parts, number of its parent)."""

    async def write(*messages, title="Bread", user="local", **chat) -> Conversation:
        row = Conversation(id=new_id(), user_id=user, title=title, created_at=NOON, updated_at=NOON, **chat)
        await add(runtime, row)
        ids = []
        for number, (role, parts, *parent) in enumerate(messages):
            above = parent[0] if parent else number - 1
            message = Message(
                id=new_id(),
                conversation_id=row.id,
                parent_id=ids[above] if above >= 0 else None,
                user_id=user,
                role=role,
                parts=parts,
                content=" ".join(part.get("text", "") for part in parts),
                created_at=NOON + timedelta(minutes=number),
            )
            await add(runtime, message)
            ids.append(message.id)
        async with runtime.db.write() as session:
            (await session.get(Conversation, row.id)).leaf_id = row.leaf_id = ids[-1] if ids else None
        return row

    return write


async def zipped(runtime, me=ME) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(b"".join([piece async for piece in exports.everything(runtime, me)])))


# ---- names of files ----


def test_a_file_is_named_after_its_date_and_title():
    assert exports.file_name("Sourdough starter", NOON, ".md") == "2025-10-20 Sourdough starter.md"


@pytest.mark.parametrize(
    ("name", "path"),
    [
        ("report.final.pdf", "report.final.pdf"),
        (".env", "env"),
        ("CON", "_CON"),
        ("aux.txt", "_aux.txt"),
        ("nul.tar.gz", "_nul.tar.gz"),
        ("console.log", "console.log"),
        ("Ends with a dot.", "Ends with a dot"),
        ("...", "File"),
        ("v1." + "long words " * 30, "v1." + ("long words " * 30)[: exports.NAME_BYTES - 3].strip()),
    ],
)
def test_a_file_in_the_zip_has_a_name_that_windows_can_unpack(name, path):
    package = exports._Package(None)
    file = File(id=new_id(), name=name, storage_path="a", created_at=NOON)
    record = package.file_record(file)
    assert record.path == f"files/{path}" and record.name == name


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("AC/DC: what? <1> | 2*", "AC DC what 1 2"),
        ("..\\..\\etc", "etc"),
        ("tab\tand\nline \x00 \u202etxt.exe", "tab and line txt.exe"),
        ("Ends with dots. . .", "Ends with dots"),
        ("  ", "Untitled"),
        (None, "Untitled"),
        ("Cre\u0301me", "Cr\u00e9me"),
    ],
)
def test_a_title_becomes_a_name_every_system_takes(title, name):
    assert exports.file_name(title, NOON, ".md") == f"2025-10-20 {name}.md"


def test_a_long_title_is_cut_by_the_room_it_takes():
    for title in ("a" * 500, "\u00fc" * 500, "\u9eba" * 500, "\U0001f35e" * 500):
        name = exports.file_name(title, NOON, ".json")
        assert 100 < len(name.encode()) < 200
        assert name.endswith(".json") and "\ufffd" not in name


# ---- the format ----


@pytest.mark.parametrize(
    "value", [1760961600, 1760961600000, "1760961600", "2025-10-20T12:00:00Z", "2025-10-20 14:00+02:00"]
)
def test_a_date_is_read_in_every_form_exports_use(value):
    assert MessageRecord(id="1", role="user", created_at=value).created_at == NOON


@pytest.mark.parametrize("value", [None, 0, "", "yesterday", 1e300, [], True, "0001-01-01T00:00:00+05:00"])
def test_a_date_nobody_can_read_is_left_out(value):
    assert MessageRecord(id="1", role="user", created_at=value).created_at is None


def test_a_date_that_has_not_come_yet_is_now():
    assert MessageRecord(id="1", role="user", created_at="2999-01-01T00:00:00Z").created_at <= now()


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00Z", "1969-12-31T23:59:59Z", -62135596800])
def test_a_date_from_before_there_were_chats_is_none(value):
    """Some apps write "no date" like this. West of Greenwich the first one is no date at all, and Windows
    can show none of them, so one such chat ended the export of everything."""
    assert exports.as_moment(value) is None


def test_what_a_newer_podium_adds_does_not_lose_the_rest():
    chat = ChatRecord.model_validate(
        {
            "id": "1",
            "title": None,
            "settings": None,
            "mood": "sunny",
            "messages": [
                {"id": "a", "role": "user", "parts": [{"type": "hologram"}, text("Hello"), "?", None], "status": None},
                {"id": "b", "role": "poltergeist", "parts": [text("Boo")]},
                "?",
            ],
        }
    )
    assert [message.id for message in chat.messages] == ["a"]
    assert [part.text for part in chat.messages[0].parts] == ["Hello"]


def test_nothing_in_a_record_is_still_going_on():
    waiting = {"type": "tool", "id": "1", "name": "send", "status": "approval", "step": 0}
    done = {"type": "tool", "id": "2", "name": "send", "status": "done", "step": 0}
    message = reply(waiting, done, status="running")
    assert message.status == "interrupted"
    assert [part.status for part in message.parts] == ["stopped", "done"]


def test_only_web_addresses_are_kept_as_sources():
    links = [{"url": "javascript:alert(1)"}, {"url": "https://bread.example"}, {"url": "file:///etc/passwd"}]
    tool = {"type": "tool", "id": "1", "name": "search", "status": "done", "sources": links}
    message = reply(tool, {"type": "sources", "items": links})
    assert [link.url for link in message.parts[0].sources] == ["https://bread.example"]
    assert [link.url for link in message.parts[1].items] == ["https://bread.example"]


def test_what_no_database_takes_is_cleaned_out():
    odd = {"a\x00": ["x\x00y", "half \ud83d", math.nan, math.inf, 1.5, None, True], "ok": "\U0001f35e"}
    assert exports.clean(odd) == {"a": ["xy", "half ?", None, None, 1.5, None, True], "ok": "\U0001f35e"}


# ---- putting replies together ----


def test_what_follows_a_result_belongs_to_the_next_step():
    made = ReplyParts()
    made.think("Hm.", 1200)
    made.say("Let me look.")
    made.call("web.search", {"query": "rye"}, "1")
    made.call("web.search", {"query": "spelt"}, "2")
    made.result("web.search", "Two hours.", "1")
    made.result("web.search", "One hour.", "2")
    made.say("Two hours.")
    assert [(part.type, part.step) for part in made.parts] == [
        ("reasoning", 0),
        ("text", 0),
        ("tool", 0),
        ("tool", 0),
        ("text", 1),
    ]
    first, second = made.parts[2:4]
    assert (first.name, first.title, first.output, second.output) == (
        "web_search",
        "web.search",
        "Two hours.",
        "One hour.",
    )


def test_a_result_finds_its_call_without_an_id():
    made = ReplyParts()
    made.call("python", {"code": "1"})
    made.call("browser", {"q": "2"})
    made.result("python", "one")
    made.result("browser", "No connection.", failed=True)
    made.result("python", "more")
    assert [(part.output, part.status) for part in made.parts] == [("one\n\nmore", "done"), ("No connection.", "error")]


def test_a_result_nobody_asked_for_is_a_step_of_its_own():
    made = ReplyParts()
    made.result("file search", "Found.")
    assert [(part.name, part.output, part.input) for part in made.parts] == [("file_search", "Found.", {})]


def test_empty_text_adds_nothing_and_a_cut_text_goes_on():
    made = ReplyParts()
    made.say("  \n")
    made.think("")
    made.say("It is")
    made.say(" gone.", goes_on=True)
    assert made.parts == [TextPart(text="It is gone.")]


def test_a_document_without_a_word_is_not_shown():
    made = ReplyParts()
    made.document("\n", "html")
    assert made.parts == []


def test_a_document_in_a_reply_is_kept_whole():
    made = ReplyParts()
    made.document("print('```')\n```\n", "python")
    made.document("# Plan\n\nRest.", "")
    assert made.parts[0].text == "````python\nprint('```')\n```\n````"
    assert made.parts[1].text == "# Plan\n\nRest."


# ---- Markdown ----


def test_markdown_says_who_said_what():
    made = as_markdown(
        MessageRecord(id="", role="user", parts=[text("How long?")]),
        reply(text("Two hours."), model={"id": "gpt-5", "name": "GPT-5", "connection": "ChatGPT"}),
        reply(text("Or three."), model={"id": "llama"}),
        reply(text("Or four.")),
    )
    assert made == (
        "# Bread\n\n20 October 2025\n\n"
        "## You\n\nHow long?\n\n"
        "## GPT-5 (ChatGPT)\n\nTwo hours.\n\n"
        "## llama\n\nOr three.\n\n"
        "## Assistant\n\nOr four.\n"
    )


def test_headings_inside_a_message_stay_below_the_name_of_the_speaker():
    answer = "# Plan\n\n##### Deep\n\n#hashtag\n\n```sh\n# a comment\n```\n\n## Next"
    made = as_markdown(reply(text(answer)))
    assert "### Plan\n\n###### Deep\n\n#hashtag\n\n```sh\n# a comment\n```\n\n#### Next" in made


@pytest.mark.parametrize(
    ("cut", "closed"),
    [
        ("```python\n# not over", "```python\n# not over\n```"),
        ("~~~\n```\n# still code", "~~~\n```\n# still code\n~~~"),
        ("```` md\n```\n# x\n```", "```` md\n```\n# x\n```\n````"),
        ("```inline``` text\n# Heading", "```inline``` text\n### Heading"),
    ],
)
def test_a_code_block_that_was_cut_off_ends_with_its_message(cut, closed):
    made = as_markdown(reply(text(cut)), MessageRecord(id="", role="user", parts=[text("Go on")]))
    assert f"{closed}\n\n## You\n\nGo on" in made


def test_html_is_text_in_the_markdown_as_it_is_in_the_chat():
    answer = "Use <b>bold</b> or `<i>`, ``a`<u>``, \\<s>.\n\n```\n<div>\n```\n\n1 < 2 > 0, <https://a.example>, a<br>b"
    shown = (
        "Use \\<b>bold\\</b> or `<i>`, ``a`<u>``, \\<s>.\n\n```\n<div>\n```\n\n1 < 2 > 0, <https://a.example>, a<br>b"
    )
    assert shown in as_markdown(reply(text(answer)))
    quote = {"type": "quote", "text": "<img src=x>"}
    assert "> \\<img src=x>" in as_markdown(MessageRecord(id="", role="user", parts=[quote]))
    chat = ChatRecord(id="chat", title="Why <br> and *not* <p>?")
    assert exports.markdown(chat) == "# Why \\<br\\> and \\*not\\* \\<p\\>?\n"


def test_what_a_person_typed_keeps_its_lines():
    typed = "Buy:\neggs\nmilk\n\n```\na\nb\n```\nThanks"
    made = as_markdown(MessageRecord(id="", role="user", parts=[text(typed)]), reply(text("One\ntwo")))
    assert "Buy:  \neggs  \nmilk\n\n```\na\nb\n```\nThanks\n" in made
    assert "One\ntwo\n" in made, "in a reply, a single line end is none in the chat either"


def test_a_page_cannot_break_out_of_its_link():
    source = {"type": "sources", "items": [{"url": "https://a.example/x>\n# Not a title", "title": "A"}]}
    made = as_markdown(reply(source))
    assert "1. [A](<https://a.example/x%3E%0A#%20Not%20a%20title>)\n" in made


def test_thinking_is_left_out_unless_it_is_wanted():
    message = reply({"type": "reasoning", "text": "It is rye.\nSo long.", "ms": 900, "step": 0}, text("Two hours."))
    assert "rye" not in as_markdown(message)
    assert "> *Thinking*\n>\n> It is rye.\n> So long.\n\nTwo hours." in as_markdown(message, thinking=True)


def test_sources_stand_once_at_the_end_of_a_reply():
    tool = {
        "type": "tool",
        "id": "1",
        "name": "web_search",
        "title": "Searching the web",
        "status": "done",
        "sources": [
            {"url": "https://a.example/1", "title": "One [1]"},
            {"url": "https://a.example/1"},
            {"url": "https://b.example/(2)"},
        ],
        "step": 0,
    }
    made = as_markdown(reply(tool, text("Two hours.", 1)))
    assert made.endswith(
        "*Searching the web*\n\nTwo hours.\n\n**Sources**\n\n"
        "1. [One \\[1\\]](<https://a.example/1>)\n2. [https://b.example/(2)](<https://b.example/(2)>)\n"
    )
    named = {"type": "sources", "items": [{"url": "https://c.example", "title": "Named"}]}
    made = as_markdown(reply(tool, text("Two hours.", 1), named))
    assert "Named" in made and "a.example" not in made


def test_files_link_to_their_copy_where_there_is_one():
    here, gone = str(new_id()), str(new_id())
    message = MessageRecord(
        id="",
        role="user",
        parts=[
            {"type": "file", "file_id": here, "name": "a [fox].png", "kind": "image"},
            {"type": "file", "file_id": gone, "name": "notes.txt", "kind": "text"},
        ],
    )
    made = as_markdown(message, files=[FileRecord(id=here, name="a [fox].png", path="files/a fox.png")])
    assert "![a \\[fox\\].png](<../files/a fox.png>)\n\n*File: notes.txt*" in made


def test_everything_else_in_a_message_is_a_quiet_line():
    made = as_markdown(
        MessageRecord(
            id="",
            role="user",
            parts=[{"type": "quote", "text": "Two\nhours"}, {"type": "skill", "name": "short_answers"}, text("Why?")],
        ),
        reply(
            {"type": "search", "id": "1", "query": "rye *dough*", "status": "done", "step": 0},
            {"type": "notice", "kind": "length", "text": "The reply reached the length limit of this model."},
            status="stopped",
        ),
        reply(status="error", error={"kind": "auth", "message": "The key was refused."}),
        reply(status="interrupted"),
    )
    for line in [
        "> Two\n> hours",
        "*With the skill short\\_answers*",
        "*Searched the web: rye \\*dough\\**",
        "*The reply reached the length limit of this model.*",
        "*This reply was stopped.*",
        "*This reply failed: The key was refused.*",
        "*This reply was cut off.*",
    ]:
        assert line in made


def test_a_chat_without_messages_is_still_a_document():
    assert as_markdown() == "# Bread\n\n20 October 2025\n"


# ---- one chat ----


async def test_one_chat_is_the_branch_being_shown(runtime, write):
    chat = await write(
        ("user", [text("How long?")]),
        ("assistant", [text("Two hours.")]),
        ("assistant", [text("Three hours.")], 0),
        settings={"effort": "high", "allowed_tools": ["send_mail"]},
    )
    record = await exports.one_chat(runtime, ME, chat.id)
    assert [message.parts[0].text for message in record.messages] == ["How long?", "Three hours."]
    kept = record.settings.model_dump(exclude_none=True)
    assert kept == {"effort": "high"}, "what tools may do is not handed on"
    assert (record.title, record.origin, record.leaf) == ("Bread", f"podium:{chat.id}", str(chat.leaf_id))
    assert ChatRecord.model_validate_json(record.model_dump_json()) == record


async def test_someone_elses_chat_cannot_be_exported(runtime, write):
    theirs = await write(("user", [text("Secret")]), user="someone-else")
    for missing in (theirs.id, new_id()):
        with pytest.raises(Problem) as problem:
            await exports.one_chat(runtime, ME, missing)
        assert problem.value.status == 404


# ---- everything ----


async def test_the_zip_holds_everything_of_a_person(runtime, write):
    project = Project(id=new_id(), user_id="local", name="Baking", instructions="Use grams.")
    picture = await runtime.storage.put("local", b"\x89PNG picture")
    notes = await runtime.storage.put("local", b"notes")
    await add(runtime, project)
    chat = await write(
        ("user", [text("Look")]), ("assistant", [text("Nice.")]), project_id=project.id, archived_at=NOON
    )
    in_chat = File(
        id=new_id(), user_id="local", conversation_id=chat.id, name="fox.png", kind="image", storage_path=picture
    )
    part = FilePart(file_id=in_chat.id, name="fox.png", kind="image").model_dump(mode="json")
    message = Message(
        id=new_id(), conversation_id=chat.id, parent_id=chat.leaf_id, user_id="local", role="user", parts=[part]
    )
    await add(runtime, in_chat, message)
    async with runtime.db.write() as session:
        (await session.get(Conversation, chat.id)).leaf_id = message.id
        await user_settings.change(session, "local", {"about": "Bakes.", "ui": {"theme": "dark"}})
    await add(
        runtime,
        File(user_id="local", project_id=project.id, name="notes.txt", kind="text", storage_path=notes),
        File(user_id="local", name="fox.png", kind="image", storage_path=picture),
        Prompt(user_id="local", name="short", content="Be brief."),
        Skill(user_id="local", name="tidy", description="Tidies.", body="Tidy up.", files={"a.md": "A"}),
        Memory(user_id="local", category="fact", content="Has two cats."),
    )
    package = await zipped(runtime)
    assert package.testzip() is None
    assert package.namelist() == [
        "podium.json",
        "files/notes.txt",
        "files/fox.png",
        "chats/2025-10-20 Bread.json",
        "chats/2025-10-20 Bread.md",
    ]
    library = json.loads(package.read("podium.json"))
    assert (library["format"], library["version"]) == ("podium", 1)
    assert library["settings"]["about"] == "Bakes." and library["settings"]["ui"] == {"theme": "dark"}
    assert (library["projects"][0]["name"], library["projects"][0]["instructions"]) == ("Baking", "Use grams.")
    assert library["projects"][0]["files"][0]["path"] == "files/notes.txt"
    assert library["files"][0]["path"] == "files/fox.png"
    assert library["prompts"][0]["content"] == "Be brief."
    assert (library["skills"][0]["body"], library["skills"][0]["files"]) == ("Tidy up.", {"a.md": "A"})
    assert library["memories"][0]["content"] == "Has two cats."
    record = json.loads(package.read("chats/2025-10-20 Bread.json"))
    assert len(record["messages"]) == 3 and record["project"] == str(project.id) and record["archived_at"]
    assert record["files"][0]["path"] == "files/fox.png", "the same contents are in the zip once"
    assert package.read("files/fox.png") == b"\x89PNG picture"
    assert "![fox.png](<../files/fox.png>)" in package.read("chats/2025-10-20 Bread.md").decode()


async def test_every_branch_is_in_the_zip_and_only_the_shown_one_in_its_markdown(runtime, write):
    await write(("user", [text("How long?")]), ("assistant", [text("Two.")]), ("assistant", [text("Three.")], 0))
    package = await zipped(runtime)
    record = json.loads(package.read("chats/2025-10-20 Bread.json"))
    assert [message["parts"][0]["text"] for message in record["messages"]] == ["How long?", "Two.", "Three."]
    assert "Two." not in package.read("chats/2025-10-20 Bread.md").decode()


async def test_no_key_token_or_sign_in_leaves_with_an_export(runtime, write):
    await write(("user", [text("Hello")]))
    await add(
        runtime,
        Connection(
            user_id="local",
            name="Private place",
            preset="openai",
            protocol="openai",
            base_url="https://models.example",
            key_cipher=b"LEAK-1",
            key_hint="LEAK-2",
            headers_cipher=b"LEAK-3",
        ),
        McpServer(user_id="local", name="LEAK-4", command="LEAK-5", env_cipher=b"LEAK-6", headers_cipher=b"LEAK-7"),
        ApiToken(user_id="local", name="LEAK-8", token_hash="LEAK-9", hint="LEAK-10"),
        Secret(user_id="local", name="brave", cipher=b"LEAK-11", hint="LEAK-12"),
        SignIn(key="LEAK-13", cipher=b"LEAK-14"),
    )
    package = await zipped(runtime)
    assert len(package.namelist()) == 3
    for name in package.namelist():
        assert b"LEAK" not in package.read(name), name
        assert b"models.example" not in package.read(name), name


async def test_nothing_of_anybody_else_and_nothing_temporary_is_in_the_zip(runtime, write):
    await write(("user", [text("Theirs")]), user="someone-else")
    await write(("user", [text("Passing")]), temporary=True)
    await write()  # got a file, but never a message
    contents = await runtime.storage.put("someone-else", b"theirs")
    await add(
        runtime,
        Project(user_id="someone-else", name="Theirs"),
        Prompt(user_id="someone-else", name="theirs", content="Theirs"),
        Skill(user_id="someone-else", name="theirs", description="Theirs", body="Theirs"),
        Memory(user_id="someone-else", category="fact", content="Theirs"),
        File(user_id="someone-else", name="theirs.txt", storage_path=contents),
    )
    package = await zipped(runtime)
    assert package.namelist() == ["podium.json"]
    assert "heirs" not in package.read("podium.json").decode()


async def test_chats_with_the_same_title_do_not_replace_each_other(runtime, write):
    for title in ("Bread", "bread", "Bread (2)"):
        await write(("user", [text(title)]), title=title)
    names = [name for name in (await zipped(runtime)).namelist() if name.endswith(".json")]
    assert len({name.casefold() for name in names}) == 4


async def test_a_file_whose_contents_are_gone_does_not_break_the_export(runtime, write):
    path = await runtime.storage.put("local", b"soon gone")
    await add(runtime, File(user_id="local", name="gone.txt", storage_path=path))
    await runtime.storage.delete(path)
    await write(("user", [text("Hello")]))
    package = await zipped(runtime)
    assert "files/gone.txt" not in package.namelist()
    assert "chats/2025-10-20 Bread.md" in package.namelist()


async def test_a_storage_that_does_not_answer_ends_the_export(runtime, monkeypatch):
    path = await runtime.storage.put("local", b"here")
    await add(runtime, File(user_id="local", name="here.txt", storage_path=path))

    async def broken(path):
        raise ConnectionError("no route")

    monkeypatch.setattr(runtime.storage, "get", broken)
    with pytest.raises(ConnectionError):
        await zipped(runtime)


async def test_a_reply_that_is_being_written_is_exported_as_far_as_it_got(runtime, write):
    chat = await write(("user", [text("Hello")]))
    await add(
        runtime,
        Message(
            conversation_id=chat.id,
            parent_id=chat.leaf_id,
            user_id="local",
            role="assistant",
            status="running",
            parts=[text("So f")],
        ),
    )
    record = json.loads((await zipped(runtime)).read("chats/2025-10-20 Bread.json"))
    assert record["messages"][1]["status"] == "interrupted"


async def test_the_zip_comes_in_pieces(runtime, write):
    for number in range(5):
        await write(("user", [text(f"Chat {number}")]), title=f"Chat {number}")
    pieces = [piece async for piece in exports.everything(runtime, ME)]
    assert len(pieces) >= 6
    assert all(pieces), "an empty piece could end the answer early"


def test_settings_nobody_can_read_are_left_out_one_by_one():
    settings = {"model": "none", "effort": ["high"], "options": {"web": True}, "allowed_tools": ["send_mail"]}
    kept = ChatRecord(id="chat", settings=settings).settings.model_dump(exclude_unset=True, exclude_none=True)
    assert kept == {"options": {"web": True}}


def test_every_kind_of_part_shows_up_in_markdown():
    """A new kind of part must not vanish from exports without anybody noticing."""
    examples = [
        TextPart(text="seen"),
        ReasoningPart(text="seen"),
        ToolPart(id="1", name="seen", status="done"),
        FilePart(file_id=new_id(), name="seen"),
        QuotePart(text="seen"),
        SkillPart(name="seen"),
        SearchPart(id="1", query="seen", status="done"),
        SourcesPart(items=[Link(url="https://seen.example")]),
        NoticePart(kind="length", text="seen"),
    ]
    kinds, _ = get_args(Part)
    assert {type(example) for example in examples} == set(get_args(kinds))
    for example in examples:
        assert "seen" in as_markdown(reply(example), thinking=True), type(example).__name__
