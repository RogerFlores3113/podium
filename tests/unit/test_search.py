"""Finding messages and file passages by their words."""

import unicodedata

import pytest
from sqlalchemy import delete, text, update

from app.db import new_id
from app.models import Chunk, Conversation, File, Message
from app.search import HIT_END, HIT_START, find_chunks, find_messages


async def chat_with(db, *texts, user_id="local", status="complete", **chat_values) -> Conversation:
    async with db.write() as session:
        chat = Conversation(user_id=user_id, **chat_values)
        session.add(chat)
        await session.flush()
        for content in texts:
            session.add(Message(conversation_id=chat.id, user_id=user_id, role="user", content=content, status=status))
    return chat


async def snippets(db, typed, **options) -> list[str]:
    async with db.read() as session:
        return [hit.snippet for hit in await find_messages(session, "local", typed, **options)]


async def test_a_message_is_found_by_its_words_and_the_matches_are_marked(db):
    chat = await chat_with(db, "Back-pressure keeps a fast producer in check", "Bake the bread at 230 degrees")
    async with db.read() as session:
        hits = await find_messages(session, "local", "producer fast")
    assert [hit.conversation_id for hit in hits] == [chat.id]
    assert f"{HIT_START}fast{HIT_END} {HIT_START}producer{HIT_END}" in hits[0].snippet


async def test_the_word_being_typed_matches_from_its_beginning(db):
    await chat_with(db, "Sourdough hydration")
    assert await snippets(db, "sourdough hyd")
    assert not await snippets(db, "sour hydration")


async def test_a_single_letter_already_finds_the_newest_messages(db):
    await chat_with(db, "apples", "avocados")
    found = await snippets(db, "a", limit=1)
    assert "avocados" in found[0].replace(HIT_START, "").replace(HIT_END, "")


@pytest.mark.parametrize("typed", ["", "   ", "\"'()*:^-", "&|!<>"])
async def test_text_without_words_finds_nothing(db, typed):
    await chat_with(db, "anything")
    assert await snippets(db, typed) == []


@pytest.mark.parametrize("typed", ["bread AND", "NOT bread", 'say "bread', "bread:*", "bread -- x'; DROP"])
async def test_search_operators_are_plain_text(db, typed):
    await chat_with(db, "say not bread and x drop")
    assert await snippets(db, typed)


@pytest.mark.parametrize(
    ("content", "typed"),
    [
        ("see example.com for it", "example.com"),
        ("see https://github.com/foo/bar for it", "foo"),
        ("open app/runs/feed.py now", "feed.py"),
        ("write to jo@example.com", "jo@example.com"),
        ("pi is 3.14 or so", "3.14"),
        ("use a <title> here", "title"),
        ("यह हिन्दी है", "हिन्दी"),
        ("a long résumé", unicodedata.normalize("NFD", "résumé")),
    ],
)
async def test_addresses_numbers_and_every_script_are_found(db, content, typed):
    await chat_with(db, content)
    [found] = await snippets(db, typed)
    assert HIT_START in found


MANY_WORDS = " ".join(f"w{number}" for number in range(20_000))


@pytest.mark.parametrize("typed", ["w" * 5_000, MANY_WORDS, "a\x00b", "\ud83d x"])
async def test_a_search_with_anything_in_it_is_answered(db, typed):
    await chat_with(db, "anything")
    async with db.read() as session:
        assert await find_messages(session, "local", typed) == []
        assert await find_chunks(session, "local", typed, [new_id()]) == []


async def test_other_peoples_and_temporary_chats_are_never_found(db):
    await chat_with(db, "secret plan", user_id="someone-else")
    await chat_with(db, "secret plan", temporary=True)
    assert await snippets(db, "secret") == []


@pytest.mark.parametrize("typed", ["bread", "b"])
async def test_a_chat_that_is_all_about_something_does_not_hide_the_others(db, typed):
    long = await chat_with(db, *["bread"] * 40)
    others = [await chat_with(db, f"a bread among {number} other words that count as well") for number in range(3)]
    await chat_with(db, *["bread"] * 40)
    async with db.read() as session:
        found = [hit.conversation_id for hit in await find_messages(session, "local", typed, limit=9)]
    assert found.count(long.id) == 3
    assert {chat.id for chat in others} < set(found)


async def test_a_reply_is_found_once_it_is_finished(db):
    await chat_with(db, "half a tho", status="running")
    assert await snippets(db, "half") == []
    async with db.write() as session:
        await session.execute(update(Message).values(content="a whole thought", status="complete"))
    assert await snippets(db, "half") == []
    assert await snippets(db, "whole thought")


async def test_deleted_chats_leave_the_index(db):
    chat = await chat_with(db, "short lived")
    async with db.write() as session:
        await session.delete(await session.get(Conversation, chat.id))
    assert await snippets(db, "short") == []
    if db.is_sqlite:
        async with db.write() as session:  # raises if the index and the table disagree
            await session.execute(text("INSERT INTO messages_fts(messages_fts, rank) VALUES ('integrity-check', 1)"))


async def test_accents_do_not_matter_on_this_computer(db):
    if not db.is_sqlite:
        pytest.skip("Postgres would need the unaccent extension")
    await chat_with(db, "résumé parsing")
    assert await snippets(db, "resume")


async def test_passages_are_found_by_any_word_of_a_question(db):
    async with db.write() as session:
        file = File(user_id="local", name="lease.pdf", storage_path="x")
        session.add(file)
        await session.flush()
        for index, content in enumerate(["The notice period is sixty days.", "Pets need written consent."]):
            session.add(Chunk(file_id=file.id, user_id="local", content=content, chunk_index=index))
    async with db.read() as session:
        hits = await find_chunks(session, "local", "What is the notice period?", [file.id])
        assert [hit.file_id for hit in hits] == [file.id]
        assert await find_chunks(session, "someone-else", "notice", [file.id]) == []
        assert await find_chunks(session, "local", "??", [file.id]) == []
        assert await find_chunks(session, "local", "notice", [new_id()]) == []
    async with db.write() as session:
        await session.execute(delete(File))
    async with db.read() as session:
        assert await find_chunks(session, "local", "notice", [file.id]) == []


async def test_the_files_that_are_not_searched_take_no_places(db):
    async with db.write() as session:
        files = [File(user_id="local", name=name, storage_path=name) for name in ("wanted", "other")]
        session.add_all(files)
        await session.flush()
        wanted, other = (file.id for file in files)
        session.add(Chunk(file_id=wanted, user_id="local", content="an apple among other words", chunk_index=0))
        for index in range(5):
            session.add(Chunk(file_id=other, user_id="local", content="apple", chunk_index=index))
    async with db.read() as session:
        assert [hit.file_id for hit in await find_chunks(session, "local", "apple", [wanted], limit=3)] == [wanted]
