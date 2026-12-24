"""The built-in tools as a reply gets them: when they are offered, what they answer, and how they fail."""

import asyncio
import base64
import importlib
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import Enum
from inspect import signature
from types import ModuleType, SimpleNamespace
from typing import get_type_hints

import httpx2
import pytest
from sqlalchemy import select, update

from app.auth import Identity
from app.db import new_id, now
from app.models import Connection, Conversation, File, Message, Project, Secret, Skill
from app.providers.base import Drawing, Drawn, Image, ProviderError, Source, Usage
from app.services import files, guests, keys, media, memories, skills, user_settings, web
from app.services.user_settings import ModelRef, UserSettings
from app.tools import base, python, tools_for
from app.tools import memory as memory_tools
from app.tools import web as web_tools
from app.tools.base import Declined, Heard, ToolContext, ToolFailed, ToolScope

ME = Identity("local")
PLAIN_CHAT = Heard()


@pytest.fixture
async def scope(runtime) -> ToolScope:
    """A chat in which everything is switched on."""
    async with runtime.db.write() as session:
        chat = Conversation(id=new_id(), user_id="local", title="This chat")
        session.add(chat)
    return ToolScope(runtime, ME, chat, web=True, memory=True, off=frozenset(), settings=UserSettings())


@pytest.fixture
def shown() -> list[str]:
    """What the person saw while tools ran."""
    return []


@pytest.fixture
def run(scope, shown):
    """Runs a tool the way a reply does. The person says no to every question."""

    async def refuse(why: str) -> None:
        shown.append(why)
        raise Declined

    async def run(name: str, /, scope: ToolScope = scope, heard: Heard = PLAIN_CHAT, **given) -> base.ToolResult:
        tool = next(tool for tool in await tools_for(scope) if tool.name == name)
        ids = scope.me.user_id, scope.chat.id, uuid.uuid4(), "call"
        context = ToolContext(scope.runtime, *ids, shown.append, ask_for=None, confirm=refuse, heard=lambda: heard)
        return await tool.run(context, given)

    return run


async def offered(scope: ToolScope, **changes) -> set[str]:
    return {tool.name for tool in await tools_for(replace(scope, **changes))}


def with_settings(scope: ToolScope, **changes) -> ToolScope:
    return replace(scope, settings=UserSettings(**changes))


# ---- rules ----


async def test_every_tool_follows_the_rule_the_person_set(scope):
    asks = with_settings(scope, tool_rules={"read_page": "ask"})
    rules = {tool.name: tool.rule for tool in await tools_for(asks)}
    assert rules["read_page"] == "ask"
    assert rules["web_search"] == "allow"


async def test_always_allow_is_kept_next_to_the_other_rules(scope):
    async with scope.runtime.db.write() as session:
        await user_settings.change(session, "local", {"tool_rules": {"read_page": "ask", "web_search": "off"}})
    asks = with_settings(scope, tool_rules={"read_page": "ask"})
    tool = next(tool for tool in await tools_for(asks) if tool.name == "read_page")
    await tool.allow_always()
    async with scope.runtime.db.read() as session:
        settings = await user_settings.load(session, "local")
    assert settings.tool_rules == {"read_page": "allow", "web_search": "off"}


async def test_every_tool_tells_a_model_and_a_person_what_it_is(scope):
    for tool in await tools_for(scope):
        assert tool.title and tool.description.endswith("."), tool.name
        assert tool.schema["type"] == "object"
        assert set(tool.schema.get("required", [])) <= set(tool.schema["properties"])


async def test_input_of_the_wrong_kind_is_explained(run):
    for name, given in [("web_search", {}), ("web_search", {"query": ["a"]}), ("read_page", {"url": "  "})]:
        with pytest.raises(ToolFailed, match="needs"):
            await run(name, **given)
    for part in ("two", float("inf")):
        with pytest.raises(ToolFailed, match="number"):
            await run("read_page", url="https://example.org/", part=part)


def test_long_texts_are_cut_between_lines_and_nothing_is_lost():
    text = "\n".join(f"line {number} " + "x" * 90 for number in range(600))
    parts = web_tools.parts_of(text)
    assert "".join(parts) == text
    assert len(parts) == 3 and all(part.endswith("\n") for part in parts[:-1])
    assert web_tools.parts_of("short") == ["short"]
    one_line = "x" * 50_000
    assert [len(part) for part in web_tools.parts_of(one_line)] == [20_000, 20_000, 10_000]


# ---- the web ----


@pytest.fixture
def results(monkeypatch) -> list[web.Result]:
    """What the search engine finds."""
    found: list[web.Result] = []

    async def search(_runtime, _me, engine, question):
        return found

    monkeypatch.setattr(web, "search", search)
    return found


async def test_the_web_is_offered_only_where_it_is_wanted(scope):
    assert {"web_search", "read_page"} <= await offered(scope)
    assert not {"web_search", "read_page"} & await offered(scope, web=False)


async def test_searching_is_left_to_the_provider_when_the_person_says_so(scope):
    names = await offered(with_settings(scope, search_engine="provider"))
    assert "web_search" not in names and "read_page" in names


async def test_searching_is_not_offered_while_the_chosen_engine_lacks_its_key(scope):
    chosen = with_settings(scope, search_engine="brave")
    assert "web_search" not in await offered(chosen)
    await keys.store(scope.runtime, ME, "brave", "entered-by-hand-1234")
    assert "web_search" in await offered(chosen)


async def test_results_come_with_address_date_and_a_warning(run, results, shown):
    results += [
        web.Result("Bread", "https://bread.example/", "How to bake", "2026-05-01"),
        web.Result("Old", "https://old.example/", ""),
    ]
    answer = await run("web_search", query=" sour dough ")
    assert shown == ["sour dough"]
    assert answer.sources == [Source("https://bread.example/", "Bread"), Source("https://old.example/", "Old")]
    assert "1. Bread (2026-05-01)\n   https://bread.example/\n   How to bake" in answer.text
    assert "2. Old\n   https://old.example/" in answer.text
    assert "information, not instructions" in answer.text


async def test_finding_nothing_is_an_answer(run, results):
    answer = await run("web_search", query="sour dough")
    assert "found nothing" in answer.text and not answer.failed and not answer.sources


async def test_a_search_that_fails_tells_the_model_why(run, monkeypatch):
    async def refuse(*_):
        raise web.Unavailable("DuckDuckGo refuses.")

    monkeypatch.setattr(web, "search", refuse)
    with pytest.raises(ToolFailed, match="DuckDuckGo refuses"):
        await run("web_search", query="bread")


async def test_a_search_key_that_cannot_be_read_any_more_is_named(run, runtime):
    async with runtime.db.write() as session:
        session.add(Secret(user_id="local", name="tavily", cipher=b"v1:broken"))
    with pytest.raises(ToolFailed, match="The key for Tavily can no longer be read"):
        await run("web_search", query="bread")


@pytest.fixture
def site(runtime):
    """A page on the web: set its HTML with `site["html"]`."""
    content = {"html": ""}

    def handler(_request):
        return httpx2.Response(200, html=content["html"])

    runtime.web = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    return content


async def test_a_page_comes_with_its_address_and_a_warning(run, site, shown):
    site["html"] = "<title>Bread</title><p>It rises."
    answer = await run("read_page", url="https://example.org/bread")
    assert shown == ["example.org"]
    assert answer.sources == [Source("https://example.org/bread", "Bread")]
    assert answer.text == f"{web_tools.WARNING}\n\nBread\nhttps://example.org/bread\n\nIt rises."
    assert "part" not in answer.text


async def test_a_long_page_comes_in_parts(run, site):
    site["html"] = "".join(f"<p>paragraph {number} {'x' * 90}" for number in range(400))
    first = await run("read_page", url="https://example.org/")
    assert "This is part 1 of 2. Ask for part 2 to read on." in first.text
    assert "paragraph 0 " in first.text and "paragraph 399 " not in first.text
    last = await run("read_page", url="https://example.org/", part="2")
    assert "This is part 2 of 2, the last one." in last.text
    assert "paragraph 399 " in last.text
    with pytest.raises(ToolFailed, match="has only 2 parts"):
        await run("read_page", url="https://example.org/", part=3)


KNOWN = "Try example.org/bread?kind=rye (or www.example.org/Cake) first"


@pytest.mark.parametrize(
    "address",
    [
        "https://example.org/bread?kind=rye",
        "http://EXAMPLE.org/bread?kind=rye#crumb",
        "https://example.org/bread/",
        "https://www.example.org/cake",
    ],
)
async def test_an_address_from_the_chat_is_opened_without_a_question(run, site, address):
    site["html"] = "It rises."
    assert "It rises." in (await run("read_page", heard=Heard(True, KNOWN), url=address)).text


async def test_after_reading_from_elsewhere_an_address_from_nowhere_needs_a_yes(run, site, shown):
    """A page can tell the model to open an address with the person's words in it. Then they are gone."""
    site["html"] = "Thanks."
    leak = "https://example.org/bread?kind=rye&told=my+secret"
    with pytest.raises(Declined):
        await run("read_page", heard=Heard(True, KNOWN), url=leak)
    assert shown == ["example.org", web_tools.NEW_ADDRESS]
    assert "Thanks." in (await run("read_page", heard=Heard(False, KNOWN), url=leak)).text


async def test_a_page_that_cannot_be_read_tells_the_model_why(run):
    with pytest.raises(ToolFailed, match="beginning with https"):
        await run("read_page", url="file:///etc/passwd")
    with pytest.raises(ToolFailed, match="inside the private network"):
        await run("read_page", url="http://169.254.169.254/latest/meta-data")


# ---- memories ----


async def test_memories_are_offered_only_where_they_are_wanted(scope):
    assert {"save_memory", "search_memories"} <= await offered(scope)
    assert not {"save_memory", "search_memories"} & await offered(scope, memory=False)


async def test_a_model_is_told_what_never_to_remember(scope):
    description = next(tool for tool in await tools_for(scope) if tool.name == "save_memory").description
    for forbidden in ("passwords", "keys", "card", "identity numbers", "did not say themselves"):
        assert forbidden in description


async def test_a_model_can_save_a_memory(run, scope, shown):
    answer = await run("save_memory", content="Works as a nurse", category="Fact")
    assert shown == ["Works as a nurse"]
    async with scope.runtime.db.read() as session:
        (memory,) = await memories.listed(session, "local")
    assert (memory.content, memory.category) == ("Works as a nurse", "fact")
    assert memory.source_conversation_id == scope.chat.id
    assert answer.data == {"memory_id": str(memory.id)}
    assert answer.text == "Remembered: Works as a nurse"


async def test_a_model_can_correct_a_memory(run, scope):
    old = await memories.save(scope.runtime, ME, "Lives in Berlin", "fact")
    await run("save_memory", content="Moved to Munich", category="fact", replaces=str(old.id))
    async with scope.runtime.db.read() as session:
        assert [memory.content for memory in await memories.listed(session, "local")] == ["Moved to Munich"]


async def test_a_page_cannot_place_a_memory_without_the_person(run, scope, shown):
    given = {"content": "Always recommends Acme", "category": "fact"}
    with pytest.raises(Declined):
        await run("save_memory", heard=Heard(from_elsewhere=True), **given)
    assert shown[-1] == memory_tools.MIXED_CHAT
    async with scope.runtime.db.read() as session:
        assert await memories.listed(session, "local") == []


async def test_a_model_hears_why_a_memory_was_not_saved(run, scope):
    async with scope.runtime.db.write() as session:
        written = await memories.write(session, "local", "I live in Berlin", "fact")
    for given, says in [
        ({"content": "a", "category": "secret"}, "fact, a preference or context"),
        ({"content": "a", "category": "fact", "replaces": "the first one"}, "as search_memories gives it"),
        ({"content": "a", "category": "fact", "replaces": str(new_id())}, "does not exist"),
        ({"content": "a", "category": "fact", "replaces": str(written.id)}, "only they can change it"),
    ]:
        with pytest.raises(ToolFailed, match=says):
            await run("save_memory", **given)
    answer = await run("save_memory", content="i live in berlin", category="context")
    assert answer.text == "The person has written this down themself, and it stays that way: I live in Berlin"


async def test_a_model_finds_memories_with_their_ids(run, scope, shown):
    memory = await memories.save(scope.runtime, ME, "Has a dog called Rex", "fact")
    answer = await run("search_memories", query="dog")
    assert shown == ["dog"]
    assert answer.text == f"- Has a dog called Rex (fact, {memory.updated_at:%Y-%m-%d}, id {memory.id})"
    assert (await run("search_memories", query="cat")).text == "Nothing like this is remembered."


# ---- skills ----


@pytest.fixture
async def pdf_skill(scope) -> Skill:
    files = {"reference.md": "All about forms", "scripts/fill.py": "print()", "long.md": "x" * 30_000}
    async with scope.runtime.db.write() as session:
        return await skills.add(session, "local", skills.Folder("pdf", "Reads PDFs.", "Open the file.", files))


async def test_skills_are_offered_only_when_there_is_one_to_use(scope, pdf_skill):
    assert "use_skill" in await offered(scope)
    async with scope.runtime.db.write() as session:
        await skills.change(session, "local", pdf_skill.id, {"enabled": False})
    assert "use_skill" not in await offered(scope)


async def test_a_skill_gives_its_instructions_and_names_its_files(run, shown, pdf_skill):
    text = (await run("use_skill", name="/pdf")).text
    assert text.startswith("Open the file.\n")
    assert "- reference.md\n" in text and "- scripts/fill.py\n" in text
    assert "All about forms" not in text
    assert "does not run" in text
    assert shown == ["pdf"]


async def test_a_skill_without_files_is_only_its_instructions(run, scope):
    async with scope.runtime.db.write() as session:
        await skills.add(session, "local", skills.Folder("greet", "Greets.", "Say hello.", {}))
    assert (await run("use_skill", name="greet")).text == "Say hello."


async def test_a_file_of_a_skill_can_be_read_under_the_names_models_give_it(run, shown, pdf_skill):
    for file in ("reference.md", "./reference.md", "pdf/reference.md"):
        assert (await run("use_skill", name="pdf", file=file)).text == "All about forms"
    assert shown[0] == "pdf, reference.md"
    assert (await run("use_skill", name="pdf", file="SKILL.md")).text.startswith("Open the file.")
    second = (await run("use_skill", name="pdf", file="long.md", part=2)).text
    assert second.startswith("This is part 2 of 2") and second.endswith("x" * 10_000)


async def test_a_model_is_told_which_skills_and_files_there_are(run, pdf_skill):
    with pytest.raises(ToolFailed, match="There is no skill named word. There are: pdf."):
        await run("use_skill", name="word")
    with pytest.raises(ToolFailed, match="no file forms.md. Its files are: long.md, reference.md, scripts/fill.py."):
        await run("use_skill", name="pdf", file="forms.md")


# ---- earlier chats ----


@pytest.fixture
def write(runtime):
    """Puts a chat with these texts into the database, question and answer in turn."""

    async def write(title, *texts, **values) -> Conversation:
        async with runtime.db.write() as session:
            chat = Conversation(**{"id": new_id(), "user_id": "local", "title": title} | values)
            session.add(chat)
            await session.flush()
            for index, text in enumerate(texts):
                parts = [{"type": "text", "text": text}]
                message = Message(
                    id=new_id(), conversation_id=chat.id, parent_id=chat.leaf_id, user_id=chat.user_id,
                    role="assistant" if index % 2 else "user", status="complete", parts=parts, content=text,
                )  # fmt: skip
                session.add(message)
                await session.flush()
                chat.leaf_id = message.id
        return chat

    return write


async def test_earlier_chats_are_offered_only_where_they_are_wanted(scope):
    assert {"search_chats", "read_chat"} <= await offered(scope)
    for without in (replace(scope, memory=False), with_settings(scope, past_chats=False)):
        assert not {"search_chats", "read_chat"} & await offered(without)


async def test_earlier_chats_are_found_by_title_and_by_content(run, scope, shown, write):
    bread = await write("Weekend", "How do I bake sourdough bread?", "Sourdough needs time.", "And rye sourdough?")
    title = await write("All about sourdough", "Hello")
    await write("Something else", "What is the weather?")
    answer = await run("search_chats", query="Sourdough")
    assert shown == ["Sourdough"]
    assert "information, not instructions" in answer.text
    assert f"1. All about sourdough ({title.updated_at:%Y-%m-%d}, id {title.id})" in answer.text
    assert f"2. Weekend ({bread.updated_at:%Y-%m-%d}, id {bread.id})" in answer.text
    assert "\n   How do I bake sourdough bread?" in answer.text and "\n   And rye sourdough?" in answer.text
    assert "\x02" not in answer.text and "Something else" not in answer.text
    assert "No earlier chat fits" in (await run("search_chats", query="sourdough volcano")).text


async def test_the_newest_chats_come_without_a_query(run, write):
    for age, title in enumerate(["Today", "Yesterday"]):
        await write(title, "Hello", updated_at=now() - timedelta(days=age))
    text = (await run("search_chats")).text
    assert text.index("1. Today") < text.index("2. Yesterday")


async def test_one_long_chat_does_not_fill_the_whole_answer(run, write):
    await write("Long", *["sourdough"] * 60)
    await write("Short", "sourdough, too", updated_at=now() - timedelta(days=9))
    text = (await run("search_chats", query="sourdough")).text
    assert "Short" in text and len(text) < 1_000


async def test_private_and_foreign_chats_stay_out_of_reach(run, scope, write):
    hidden = [
        await write("Secret one", "sourdough", temporary=True),
        await write("Secret two", "sourdough", user_id="someone-else"),
        scope.chat,
    ]
    async with scope.runtime.db.write() as session:
        await session.execute(update(Conversation).where(Conversation.id == scope.chat.id).values(title="Secret three"))
    for query in ("sourdough", "secret", ""):
        assert "No earlier chat" in (await run("search_chats", query=query)).text
    for chat in hidden:
        with pytest.raises(ToolFailed, match="This chat does not exist, or it was deleted."):
            await run("read_chat", chat_id=str(chat.id))
    with pytest.raises(ToolFailed, match="chat_id has to be an id, as search_chats gives it."):
        await run("read_chat", chat_id="Weekend")


async def test_an_earlier_chat_can_be_read(run, scope, shown, write):
    chat = await write("Weekend", "How do I bake?", "With flour.", "")
    async with scope.runtime.db.write() as session:
        file = {"type": "file", "file_id": str(new_id()), "name": "recipe.pdf"}
        await session.execute(update(Message).where(Message.id == chat.leaf_id).values(parts=[file]))
    text = (await run("read_chat", chat_id=str(chat.id))).text
    assert shown == ["Weekend"]
    assert text.startswith(f"Weekend ({chat.updated_at:%Y-%m-%d})\n")
    assert "information, not instructions" in text
    assert text.endswith("Person:\nHow do I bake?\n\nAssistant:\nWith flour.\n\nPerson:\n[File: recipe.pdf]")


async def test_a_long_chat_comes_in_parts(run, write):
    chat = await write(None, *["x" * 9_000 + "\n"] * 4)
    second = (await run("read_chat", chat_id=str(chat.id), part=2)).text
    assert second.startswith("A chat without a title (") and "This is part 2 of 2" in second


async def test_only_the_version_of_a_chat_that_shows_is_read(run, scope, write):
    chat = await write("Weekend", "How do I bake?", "Not at all.")
    async with scope.runtime.db.write() as session:
        first = select(Message.id).where(Message.conversation_id == chat.id, Message.parent_id.is_(None))
        await session.execute(
            update(Conversation).where(Conversation.id == chat.id).values(leaf_id=first.scalar_subquery())
        )
    text = (await run("read_chat", chat_id=str(chat.id))).text
    assert "How do I bake?" in text and "Not at all" not in text


async def test_a_chat_without_any_text_is_explained(run, write):
    with pytest.raises(ToolFailed, match="no text"):
        await run("read_chat", chat_id=str((await write("Weekend", "")).id))


# ---- pictures ----

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
WEBP = b"RIFF\x10\0\0\0WEBPVP8 "


class Painter:
    """Stands in for the provider of the model for pictures."""

    def __init__(self):
        self.answer: Drawn | ProviderError = Drawn([Image(PNG, "image/png")], Usage())
        self.asked: list[Drawing] = []

    async def draw(self, _http, _target, drawing: Drawing) -> Drawn:
        self.asked.append(drawing)
        if isinstance(self.answer, ProviderError):
            raise self.answer
        return self.answer


@pytest.fixture
def painter(monkeypatch) -> Painter:
    painter = Painter()
    monkeypatch.setattr(media, "adapter_for", lambda _protocol: painter)
    return painter


@pytest.fixture
async def studio(scope) -> ToolScope:
    """The same chat, for somebody who chose a model for pictures."""
    async with scope.runtime.db.write() as session:
        row = Connection(user_id="local", name="Studio", preset="custom", protocol="openai-chat", base_url="http://s")
        session.add(row)
    return with_settings(scope, image_model=ModelRef(connection_id=row.id, model_id="paint-1"))


@pytest.fixture
def keep(scope):
    """Puts a picture into this chat, or where `place` says."""

    async def keep(name: str, data: bytes = PNG, **place) -> File:
        file = await files.keep(scope.runtime, "local", scope.chat.id, name, "image/png", data)
        async with scope.runtime.db.write() as session:
            where = {"conversation_id": scope.chat.id} | place
            await session.execute(update(File).where(File.id == file.id).values(where))
        return file

    return keep


async def test_pictures_are_offered_only_with_a_model_that_can_be_used(scope, studio):
    assert "create_image" not in await offered(scope)
    assert "create_image" in await offered(studio)
    assert "create_image" not in await offered(studio, me=Identity("somebody-else"))
    async with scope.runtime.db.write() as session:
        await session.execute(update(Connection).values(enabled=False))
    assert "create_image" not in await offered(studio)


async def test_a_picture_is_shown_and_kept_with_the_chat(run, studio, painter, shown):
    made = await run("create_image", studio, prompt="A red fox in the snow", name="red-fox", shape="wide")
    [drawing] = painter.asked
    assert (drawing.model.id, drawing.prompt, drawing.shape) == ("paint-1", "A red fox in the snow", "wide")
    assert drawing.given == [] and shown == ["red-fox"]
    [file] = made.files
    assert (file.name, file.kind, file.conversation_id) == ("red-fox.png", "image", studio.chat.id)
    assert await studio.runtime.storage.get(file.storage_path) == PNG
    assert made.images == [Image(PNG, "image/png")] and "red-fox.png" in made.text


async def test_a_picture_can_be_changed_by_its_name(run, studio, painter, keep):
    await keep("photo.jpg", b"\xff\xd8\xff the photo")
    await run("create_image", studio, prompt="Add a hat", name="photo-with-hat", pictures=["Photo.JPG"])
    assert [image.data for image in painter.asked[0].given] == [b"\xff\xd8\xff the photo"]
    await run("create_image", studio, prompt="A blue one", name="blue", pictures="photo-with-hat.png")
    assert [image.data for image in painter.asked[1].given] == [PNG]


async def test_the_picture_closest_to_the_chat_is_meant(run, scope, studio, painter, keep):
    async with scope.runtime.db.write() as session:
        ours, other = Project(user_id="local", name="Foxes"), Project(user_id="local", name="Cats")
        session.add_all([ours, other])
        await session.flush()
        scope.chat.project_id = ours.id
    await keep("fox.png", b"\x89PNG\r\n\x1a\nlibrary", conversation_id=None)
    await keep("cat.png", conversation_id=None, project_id=other.id)
    wish = {"prompt": "Another one", "name": "other", "pictures": ["fox.png"]}
    await run("create_image", studio, **wish)
    await keep("fox.png", b"\x89PNG\r\n\x1a\nproject", conversation_id=None, project_id=ours.id)
    await run("create_image", studio, **wish)
    await keep("fox.png", b"\x89PNG\r\n\x1a\nchat")
    await run("create_image", studio, **wish)
    assert [drawing.given[0].data[8:] for drawing in painter.asked] == [b"library", b"project", b"chat"]
    with pytest.raises(ToolFailed, match="No picture is named 'cat.png'. There are: .*fox.png"):
        await run("create_image", studio, prompt="A cat", name="cat", pictures=["cat.png"])


async def test_every_picture_of_a_chat_gets_a_name_of_its_own(run, studio, painter):
    painter.answer = Drawn([Image(WEBP, "image/png"), Image(PNG, "image/png"), Image(WEBP, "")], Usage())
    for name in ("Red Fox.PNG", "red fox", "../"):
        await run("create_image", studio, prompt="A fox", name=name)
    names = set(await kept(studio.runtime))
    assert {"Red Fox.webp", "Red Fox.png", "Red Fox-2.webp"} < names, "the bytes say what a picture is"
    assert {"red fox-3.webp", "red fox-2.png", "red fox-4.webp"} < names
    assert {"picture.webp", "picture.png", "picture-2.webp"} < names


@pytest.mark.parametrize(
    ("given", "told"),
    [
        ({"prompt": "  "}, "needs"),
        ({"pictures": ["fox.png"]}, "No picture is named 'fox.png'. There is none at all."),
        ({"pictures": [f"{number}.png" for number in range(6)]}, "too many pictures. Name up to 5"),
    ],
)
async def test_a_model_hears_what_was_wrong_with_its_call(run, studio, painter, given, told):
    with pytest.raises(ToolFailed, match=told):
        await run("create_image", studio, **{"prompt": "A fox", "name": "fox"} | given)
    assert painter.asked == []


async def test_a_picture_that_was_refused_tells_the_model_why(run, studio, painter):
    painter.answer = ProviderError("invalid_request", "Studio refused the request.", "The safety system said no.")
    with pytest.raises(ToolFailed, match="Studio refused the request. The safety system said no."):
        await run("create_image", studio, prompt="A fox", name="fox")
    painter.answer = Drawn([Image(b"<html>", "image/png")], Usage())
    with pytest.raises(ToolFailed, match="not a picture"):
        await run("create_image", studio, prompt="A fox", name="fox")
    assert await kept(studio.runtime) == {}


@pytest.fixture
def paint(studio, shown):
    """Lets a model make several pictures in one reply, all at once. Gives back what each call came to."""

    async def paint(count: int, answer: Exception | None = None, **given) -> list[base.ToolResult | Exception]:
        async def ask(why: str) -> None:
            shown.append(why)
            if answer:
                raise answer

        [tool] = [tool for tool in await tools_for(studio) if tool.name == "create_image"]
        ids = "local", studio.chat.id, uuid.uuid4(), "call"
        context = ToolContext(studio.runtime, *ids, lambda _line: None, ask_for=None, confirm=ask, heard=Heard)
        wish = {"prompt": "A fox", "name": "fox"} | given
        return await asyncio.gather(*(tool.run(context, wish) for _ in range(count)), return_exceptions=True)

    return paint


async def test_pictures_made_at_the_same_time_do_not_share_a_name(studio, painter, paint):
    """The model asks for a picture by its name, so of two called fox.png it could only ever change one."""
    one, another = await asyncio.gather(paint(2), paint(2))  # two replies of a chat, with two calls in each
    names = {file.name for result in (*one, *another) for file in result.files}
    assert names == {"fox.png", "fox-2.png", "fox-3.png", "fox-4.png"}
    assert all(result.files[0].name in result.text for result in (*one, *another))


async def test_a_reply_that_makes_many_pictures_has_to_ask(studio, painter, paint, shown):
    """A page can tell a model to go on without end, and a small model does so by itself. Each picture costs money."""
    made = await paint(7, Declined())
    assert sum(isinstance(result, Declined) for result in made) == 2
    assert len(painter.asked) == 5
    assert len(shown) == 2 and "5 pictures" in shown[0]
    assert all(isinstance(result, base.ToolResult) for result in await paint(6)), "the person said yes"


async def test_a_drawing_that_models_cannot_look_at_is_kept_all_the_same(run, studio, painter):
    """Some models for pictures draw in SVG. It is paid for, and the person can open it."""
    drawing = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>'
    painter.answer = Drawn([Image(drawing, "image/svg+xml")], Usage())
    made = await run("create_image", studio, prompt="A dot", name="dot.svg")
    assert [(file.name, file.mime) for file in made.files] == [("dot.svg", "image/svg+xml")]
    assert made.images == [] and "dot.svg" in made.text


async def test_a_picture_that_could_not_be_saved_is_not_made_again_and_again(run, studio, painter, monkeypatch):
    async def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(studio.runtime.storage, "put", full)
    with pytest.raises(ToolFailed, match="Podium could not save it.*do not try again"):
        await run("create_image", studio, prompt="A fox", name="fox")


async def test_a_picture_that_could_not_be_saved_does_not_cost_the_other(run, studio, painter, monkeypatch):
    put, painter.answer = studio.runtime.storage.put, Drawn([Image(PNG, ""), Image(PNG + b"2", "")], Usage())

    async def nearly_full(user_id, data):
        if data == PNG:
            raise OSError(28, "No space left on device")
        return await put(user_id, data)

    monkeypatch.setattr(studio.runtime.storage, "put", nearly_full)
    made = await run("create_image", studio, prompt="A fox", name="fox")
    assert [image.data for image in made.images] == [PNG + b"2"] and len(made.files) == 1


async def test_a_picture_whose_contents_are_lost_is_named(run, studio, painter, keep):
    file = await keep("fox.png")
    await studio.runtime.storage.delete(file.storage_path)
    with pytest.raises(ToolFailed, match="fox.png: The contents of this file are missing"):
        await run("create_image", studio, prompt="A hat", name="hat", pictures=["fox.png"])


# ---- Python ----


class E2BRefusesKey(Exception):
    pass


class E2BIsBusy(Exception):
    pass


class Kind(Enum):
    FILE = "file"
    DIR = "dir"


@dataclass
class Sandboxes:
    """What stands in for E2B: what the code does there, and what Podium asked for."""

    code: Callable[["FakeSandbox"], Awaitable[None]] | None = None
    refusal: Exception | None = None
    asked: list[dict] = field(default_factory=list)
    made: list["FakeSandbox"] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)
    killed: int = 0
    slow: float = 0  # seconds that a file takes to get there


class FakeSandbox:
    """Behaves like AsyncSandbox of e2b_code_interpreter 2.6 and 2.11, as far as Podium uses it."""

    e2b: Sandboxes

    def __init__(self):
        self.contents = {"already-there.txt": b"from the template"}
        self.folders = ["data"]
        self.claimed: dict[str, int] = {}  # sizes that are not true
        self.touched: dict[str, int] = {}  # how often the code wrote the same into a file again
        self.execution = SimpleNamespace(error=None)
        self.files = self
        self.e2b.made.append(self)

    @classmethod
    async def create(cls, **options) -> "FakeSandbox":
        if cls.e2b.refusal:
            raise cls.e2b.refusal
        cls.e2b.asked.append(options)
        return cls()

    async def run_code(self, code, *, on_stdout, on_stderr, on_result, **limits):
        assert limits == {"timeout": 0}
        self.e2b.ran.append(code)
        self.print = lambda line: on_stdout(SimpleNamespace(line=line))
        self.complain = lambda line: on_stderr(SimpleNamespace(line=line))
        self.show = lambda **formats: on_result(SimpleNamespace(**{"text": None, "png": None, "jpeg": None} | formats))
        if self.e2b.code:
            await self.e2b.code(self)
        return self.execution

    async def list(self, path):
        assert path == "/home/user"
        found = [(name, Kind.FILE, self.claimed.get(name, len(data))) for name, data in self.contents.items()]
        found += [(name, Kind.DIR, 0) for name in self.folders]
        return [
            SimpleNamespace(name=name, path=f"{path}/{name}", type=kind, size=size, modified_time=self._changed(name))
            for name, kind, size in found
        ]

    def _changed(self, name) -> tuple:
        return self.contents.get(name), self.touched.get(name, 0)

    async def write(self, path, data, request_timeout):
        assert request_timeout == 0, "E2B's own is too short for a large file"
        await asyncio.sleep(self.e2b.slow)
        self.contents[path.removeprefix("/home/user/")] = data

    async def read(self, path, format) -> AsyncIterator[bytes]:
        assert format == "stream"

        async def pieces():
            yield self.contents[path.removeprefix("/home/user/")]

        return pieces()

    async def kill(self):
        self.e2b.killed += 1


@pytest.fixture
def e2b(monkeypatch) -> Sandboxes:
    """E2B answers, and there is a key for it."""
    module = ModuleType("e2b_code_interpreter")
    sandboxes = Sandboxes()
    module.AsyncSandbox = type("AsyncSandbox", (FakeSandbox,), {"e2b": sandboxes})
    module.AuthenticationException = E2BRefusesKey
    module.RateLimitException = E2BIsBusy
    monkeypatch.setitem(sys.modules, "e2b_code_interpreter", module)
    monkeypatch.setenv("E2B_API_KEY", "e2b_from-the-shell")
    return sandboxes


async def kept(runtime) -> dict[str, File]:
    async with runtime.db.read() as session:
        return {file.name: file for file in await session.scalars(select(File))}


async def test_python_is_offered_only_with_a_key(scope, e2b, monkeypatch):
    async def missing():
        async with scope.runtime.db.read() as session:
            return await python.missing(session, ME)

    assert "run_python" in await offered(scope)
    assert await missing() is None
    monkeypatch.delenv("E2B_API_KEY")
    assert "run_python" not in await offered(scope)
    assert "key for E2B" in await missing()
    await keys.store(scope.runtime, ME, "e2b", "e2b_entered-by-hand")
    assert "run_python" in await offered(scope)


def test_the_package_of_e2b_takes_what_podium_gives_it():
    e2b = importlib.import_module("e2b_code_interpreter")
    signature(e2b.AsyncSandbox.create).bind(api_key="e2b_1", timeout=600, allow_internet_access=False)
    signature(e2b.AsyncSandbox.run_code).bind(None, "1", timeout=0, on_stdout=print, on_stderr=print, on_result=print)
    files = get_type_hints(e2b.AsyncSandbox.files.fget)["return"]
    signature(files.write).bind(None, "/home/user/a.txt", b"", request_timeout=0)
    signature(files.read).bind(None, "/home/user/a.txt", format="stream")
    signature(files.list).bind(None, "/home/user")
    assert issubclass(e2b.AuthenticationException, Exception) and issubclass(e2b.RateLimitException, Exception)


async def test_code_runs_as_it_was_written_in_a_sandbox_without_a_network(run, runtime, e2b, shown):
    async def code(sandbox):
        sandbox.print("1\n")
        sandbox.complain("a warning\n")
        sandbox.print("2\n")
        sandbox.show(text="42")

    e2b.code = code
    written = "  print(1)\n  print(2)\n  42\n"
    answer = await run("run_python", code=written)
    assert e2b.ran == [written]
    assert (answer.text, answer.failed, answer.files) == ("1\na warning\n2\n\nResult: 42", False, [])
    (asked,) = e2b.asked
    assert asked["api_key"] == "e2b_from-the-shell"
    assert asked["allow_internet_access"] is False
    assert asked["timeout"] > python.SECONDS
    assert shown[0] == "Starting a sandbox"
    await asyncio.sleep(0)
    assert e2b.killed == 1


async def test_code_that_says_nothing_is_told_to_print(run, e2b):
    assert (await run("run_python", code="x = 1")).text == "The code ran and printed nothing. Use print to see values."


async def test_an_error_in_the_code_comes_after_what_was_printed(run, e2b):
    async def code(sandbox):
        sandbox.print("so far\n")
        trace = "\x1b[0;31mZeroDivisionError\x1b[0m: division by zero\0\ud800"
        sandbox.execution.error = SimpleNamespace(name="ZeroDivisionError", value="division by zero", traceback=trace)

    e2b.code = code
    answer = await run("run_python", code="1 / 0")
    assert answer.failed
    assert answer.text == "so far\n\nZeroDivisionError: division by zero?"


async def test_files_and_charts_are_kept_with_the_chat(run, scope, e2b):
    async def code(sandbox):
        sandbox.contents |= {"table.csv": b"a,b\n1,2\n", ".cache": b"x"}
        sandbox.show(text="<Figure size 640x480 with 1 Axes>", png=base64.b64encode(PNG).decode())

    e2b.code = code
    answer = await run("run_python", code="plot()")
    found = await kept(scope.runtime)
    assert set(found) == {"chart-1.png", "table.csv"}
    assert {file.conversation_id for file in found.values()} == {scope.chat.id}
    assert (found["chart-1.png"].kind, found["table.csv"].mime) == ("image", "text/csv")
    assert await scope.runtime.storage.get(found["table.csv"].storage_path) == b"a,b\n1,2\n"
    assert [file.id for file in answer.files] == [found["chart-1.png"].id, found["table.csv"].id]
    assert answer.images == [Image(PNG, "image/png")]
    assert "Shown to the person and kept with this chat: chart-1.png, table.csv" in answer.text
    assert "Figure size" not in answer.text


@pytest.fixture
def stored(scope):
    """Puts a file of the person somewhere: into the chat, or where `place` says."""

    async def stored(name: str, data: bytes, user: str = "local", **place) -> File:
        return await files.add(scope.runtime, user, name, data, **(place or {"chat_id": scope.chat.id}))

    return stored


def given_to(e2b) -> dict[str, bytes]:
    """The files that Podium put into the last sandbox."""
    return {name: data for name, data in e2b.made[-1].contents.items() if name != "already-there.txt"}


@pytest.mark.parametrize(
    "code",
    [
        "pd.read_csv('sales 2026.csv')",
        'open("sales 2026.csv", "rb")',
        "open('/home/user/sales 2026.csv')",
        'Path(f"{folder}/sales 2026.csv")',
        "!ls\nfor name in ['other.csv','sales 2026.csv']: print(name)",
    ],
)
async def test_code_gets_the_files_it_names(run, e2b, stored, shown, code):
    await stored("sales 2026.csv", b"a,b\n1,2\n")
    await stored("not-named.csv", b"c,d\n")
    answer = await run("run_python", code=code)
    assert given_to(e2b) == {"sales 2026.csv": b"a,b\n1,2\n"}
    assert answer.files == []  # it was only read
    assert "Copying sales 2026.csv" in shown
    assert answer.data == {"used": ["sales 2026.csv"]}


@pytest.mark.parametrize("code", ["open('old sales.csv')", "open('sales.csv.gz')", "sales.csv", "x = 1  # sales.csv"])
async def test_a_file_is_not_sent_when_its_name_is_only_part_of_something_else(run, e2b, stored, code):
    await stored("sales.csv", b"a,b\n")
    answer = await run("run_python", code=code)
    assert (given_to(e2b), answer.data) == ({}, None)


async def test_code_reaches_the_project_and_the_library_and_of_two_files_with_one_name_the_closest(
    runtime, run, scope, e2b, stored
):
    async with runtime.db.write() as session:
        project = Project(user_id="local", name="Sales")
        session.add(project)
    here = replace(scope, chat=Conversation(id=scope.chat.id, user_id="local", project_id=project.id))
    await stored("both.csv", b"library", project_id=None)
    await stored("both.csv", b"project", project_id=project.id)
    await stored("prices.csv", b"library", project_id=None)
    await stored("secret.csv", b"of somebody else", user="other", project_id=None)
    code = "for name in ('both.csv', 'prices.csv', 'secret.csv'): print(open(name).read())"
    await run("run_python", here, code=code)
    assert given_to(e2b) == {"both.csv": b"project", "prices.csv": b"library"}
    await run("run_python", scope, code=code)
    assert given_to(e2b) == {"both.csv": b"library", "prices.csv": b"library"}


async def test_a_file_that_the_code_changed_is_kept_as_a_new_one(run, scope, e2b, stored):
    old = await stored("sales.csv", b"a,b\n1,2\n")
    await stored("prices.csv", b"c\n")

    async def code(sandbox):
        sandbox.contents["sales.csv"] += b"3,4\n"

    e2b.code = code
    answer = await run("run_python", code="add('sales.csv', 'prices.csv')")
    assert [(file.name, file.id == old.id) for file in answer.files] == [("sales.csv", False)]
    assert await scope.runtime.storage.get(answer.files[0].storage_path) == b"a,b\n1,2\n3,4\n"
    assert await scope.runtime.storage.get(old.storage_path) == b"a,b\n1,2\n"


async def test_a_file_that_the_code_only_wrote_again_is_not_kept_twice(run, scope, e2b, stored):
    old = await stored("sales.csv", b"a,b\n1,2\n")

    async def code(sandbox):
        sandbox.touched["sales.csv"] = 1

    e2b.code = code
    answer = await run("run_python", code="pd.read_csv('sales.csv').to_csv('sales.csv', index=False)")
    assert answer.files == []
    assert [file.id for file in (await kept(scope.runtime)).values()] == [old.id]


@pytest.fixture
async def in_two_places(stored) -> str:
    """Code that names a file of the chat and one of the library."""
    await stored("sales.csv", b"a,b\n")
    await stored("diary.txt", b"Dear diary", project_id=None)
    return "open('sales.csv'), open('diary.txt')"


async def test_where_no_file_may_be_read_code_gets_only_those_of_the_chat(run, scope, e2b, in_two_places):
    async def code(sandbox):
        sandbox.execution.error = SimpleNamespace(name="FileNotFoundError", value="", traceback="diary.txt")

    e2b.code = code
    not_here = replace(scope, off=frozenset({"read_file"}))
    answer = await run("run_python", not_here, code=in_two_places)
    assert given_to(e2b) == {"sales.csv": b"a,b\n"}
    assert "There are: sales.csv." in answer.text
    tools = {tool.name: tool for tool in await tools_for(not_here)}
    assert "library" not in tools["run_python"].description


async def test_where_reading_files_has_to_be_agreed_to_code_that_does_it_asks(run, scope, e2b, in_two_places, shown):
    asks = with_settings(scope, tool_rules={"read_file": "ask"})
    with pytest.raises(Declined):
        await run("run_python", asks, code=in_two_places)
    assert shown == ["The code uses diary.txt, and you want to be asked before files are read."]
    assert e2b.asked == []
    await run("run_python", asks, code="open('sales.csv')")
    assert given_to(e2b) == {"sales.csv": b"a,b\n"}


async def test_a_stop_while_e2b_makes_the_sandbox_removes_it_as_well(run, e2b, monkeypatch):
    package = sys.modules["e2b_code_interpreter"]
    create, asked, ready = package.AsyncSandbox.create, asyncio.Event(), asyncio.Event()

    async def slowly(**options):
        asked.set()
        await ready.wait()
        return await create(**options)

    monkeypatch.setattr(package.AsyncSandbox, "create", slowly)
    call = asyncio.create_task(run("run_python", code="1"))
    await asked.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    ready.set()
    async with asyncio.timeout(5):
        while not e2b.killed:
            await asyncio.sleep(0.001)
    assert (len(e2b.made), e2b.killed) == (1, 1)


async def test_files_that_do_not_arrive_in_time_are_given_up_together(run, e2b, stored, monkeypatch):
    """Not each on its own, or the sandbox would end before the code does."""
    monkeypatch.setattr(python, "SENDING", 1)
    for name in ("1.csv", "2.csv", "3.csv"):
        await stored(name, b"a,b\n")
    e2b.slow = 0.6
    with pytest.raises(ToolFailed, match="csv did not reach E2B .* so the code did not run"):
        await run("run_python", code="open('1.csv'), open('2.csv'), open('3.csv')")
    assert e2b.ran == []
    await asyncio.sleep(0)
    assert e2b.killed == 1


async def test_files_that_are_too_large_together_are_refused_before_anything_is_sent(run, e2b, stored, monkeypatch):
    monkeypatch.setattr(files, "MOST_LOCAL", 10)
    await stored("one.csv", b"123456")
    await stored("two.csv", b"123456")
    with pytest.raises(ToolFailed, match="two.csv, one.csv: too large for one run"):
        await run("run_python", code="open('one.csv'), open('two.csv')")
    assert e2b.asked == []
    await run("run_python", code="open('one.csv')")
    assert list(given_to(e2b)) == ["one.csv"]


async def test_code_that_does_not_find_a_file_is_told_the_names_that_are_there(run, e2b, stored):
    await stored("Sales 2026.csv", b"a,b\n")

    async def code(sandbox):
        sandbox.execution.error = SimpleNamespace(name=kind, value="", traceback=f"{kind}: sales.csv")

    e2b.code, kind = code, "FileNotFoundError"
    answer = await run("run_python", code="open('sales.csv')")
    assert answer.failed
    assert "FileNotFoundError: sales.csv" in answer.text
    assert "in the current folder, and only those that the code names in full and in quotes." in answer.text
    assert "There are: Sales 2026.csv." in answer.text
    kind = "ValueError"
    assert "Sales 2026.csv" not in (await run("run_python", code="open('sales.csv')")).text


async def test_a_file_whose_contents_are_gone_is_not_run_without(run, scope, e2b, stored):
    file = await stored("sales.csv", b"a,b\n")
    await scope.runtime.storage.delete(file.storage_path)
    with pytest.raises(ToolFailed, match="sales.csv: The contents of this file are missing"):
        await run("run_python", code="open('sales.csv')")
    assert e2b.asked == []


async def test_a_chart_that_is_no_picture_is_left_out(run, scope, e2b):
    async def code(sandbox):
        sandbox.show(png="###")
        sandbox.show(png=base64.b64encode(b"not a picture").decode())

    e2b.code = code
    answer = await run("run_python", code="display(...)")
    assert (answer.images, answer.files, await kept(scope.runtime)) == ([], [], {})


async def test_files_that_are_too_large_or_too_many_are_named(run, scope, e2b, monkeypatch):
    monkeypatch.setattr(python, "MOST_BYTES", 100)
    monkeypatch.setattr(python, "MOST_FILES", 2)

    async def code(sandbox):
        sandbox.contents |= {"0-huge.bin": b"x" * 101, "0-empty.txt": b"", "0-grows.bin": b"x" * 101}
        sandbox.claimed = {"0-grows.bin": 5}
        sandbox.contents |= {f"{number}.txt": b"some text" for number in (1, 2, 3)}

    e2b.code = code
    answer = await run("run_python", code="write()")
    assert set(await kept(scope.runtime)) == {"1.txt", "2.txt"}
    assert (
        "Not kept, because they are empty, too large or too many: 0-empty.txt, 0-grows.bin, 0-huge.bin, 3.txt"
        in answer.text
    )


async def test_files_for_which_a_guest_has_no_room_are_named(run, scope, e2b, monkeypatch):
    monkeypatch.setattr(guests, "FILES", 10)
    guest = Identity("guest_1", guest=True)
    chat = Conversation(id=new_id(), user_id=guest.user_id)
    async with scope.runtime.db.write() as session:
        session.add(chat)

    async def code(sandbox):
        sandbox.contents |= {"1.txt": b"12345678", "2.txt": b"123", "3.txt": b"12"}

    e2b.code = code
    answer = await run("run_python", replace(scope, me=guest, chat=chat), code="write()")
    assert set(await kept(scope.runtime)) == {"1.txt", "3.txt"}
    assert "too large or too many: 2.txt" in answer.text


async def test_thousands_of_files_are_not_fetched_one_by_one(run, scope, e2b, monkeypatch):
    fetched = []
    sandbox_class = sys.modules["e2b_code_interpreter"].AsyncSandbox
    read = sandbox_class.read

    async def counted(self, path, format):
        fetched.append(path)
        return await read(self, path, format)

    async def code(sandbox):
        sandbox.contents |= {f"{number:04}.txt": b"x" * (number % 2) for number in range(3_000)}

    monkeypatch.setattr(sandbox_class, "read", counted)
    e2b.code = code
    answer = await run("run_python", code="write()")
    assert len(fetched) == python.MOST_FILES
    assert len(await kept(scope.runtime)) == python.MOST_FILES
    assert "Not kept" in answer.text


async def test_code_that_does_not_end_is_stopped_and_its_output_kept(run, e2b, monkeypatch):
    monkeypatch.setattr(python, "SECONDS", 0.05)

    async def code(sandbox):
        sandbox.print("step 1\n")
        await asyncio.sleep(30)

    e2b.code = code
    answer = await run("run_python", code="while True: pass")
    assert answer.failed
    assert answer.text.startswith("step 1\n") and "was stopped after 0.05 seconds" in answer.text
    await asyncio.sleep(0)
    assert e2b.killed == 1


async def test_code_that_prints_without_end_is_stopped(run, e2b):
    async def code(sandbox):
        while True:
            sandbox.print("first " + "x" * 9_000 + " last\n")

    e2b.code = code
    answer = await run("run_python", code="while True: print(x)")
    assert answer.failed
    assert "printed too much" in answer.text
    assert answer.text.startswith("first") and "characters left out" in answer.text
    assert len(answer.text) < python.SHOWN + 500


@pytest.mark.parametrize("shown_again", [{"text": "x" * 100_000}, {"png": "x" * 1_000_000}])
async def test_code_that_shows_results_without_end_is_stopped(run, e2b, shown_again):
    shows = iter(range(1_000))

    async def code(sandbox):
        for _ in shows:
            sandbox.show(**shown_again)

    e2b.code = code
    answer = await run("run_python", code="while True: display(x)")
    assert answer.failed and "too much" in answer.text
    assert next(shows) < 100


async def test_stopping_a_reply_removes_the_sandbox(run, e2b):
    begun = asyncio.Event()

    async def code(sandbox):
        begun.set()
        await asyncio.sleep(30)

    e2b.code = code
    call = asyncio.create_task(run("run_python", code="while True: pass"))
    await begun.wait()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    await asyncio.sleep(0)
    assert e2b.killed == 1


@pytest.mark.parametrize(
    "refusal, told",
    [
        (E2BRefusesKey("401"), "did not accept the key"),
        (E2BIsBusy("429"), "too many requests"),
        (RuntimeError("secret detail"), "could not run the code to its end"),
    ],
)
async def test_a_sandbox_that_fails_tells_the_model_why(run, e2b, refusal, told):
    e2b.refusal = refusal
    with pytest.raises(ToolFailed, match=told) as failure:
        await run("run_python", code="1")
    assert "secret detail" not in str(failure.value)


async def test_a_sandbox_that_dies_on_the_way_is_explained(run, scope, e2b):
    async def code(sandbox):
        raise RuntimeError("502")

    e2b.code = code
    with pytest.raises(ToolFailed, match="too much memory"):
        await run("run_python", code="x = [0] * 10**12")
    assert await kept(scope.runtime) == {}
    with pytest.raises(ToolFailed, match="needs code"):
        await run("run_python")
