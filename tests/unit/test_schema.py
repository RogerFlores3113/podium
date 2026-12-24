"""New databases start complete. Old ones are carried over without losing a message."""

import asyncio
import json
import re
import struct
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import select, text

import app
from app import models, schema
from app.db import Base, Database
from app.schema import KNOWN, NEWEST, NewerDatabase, OtherDatabase, back_up, prepare
from app.search import find_chunks, find_messages
from tests.conftest import empty_postgres, needs_postgres

MIGRATIONS = Path(app.__file__).parent / "migrations"
OLD_HEAD = "e7f3a1b9c042"


def sqlite_at(path) -> Database:
    return Database(f"sqlite+aiosqlite:///{path}")


def test_the_known_versions_are_exactly_the_migration_files():
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS))
    scripts = ScriptDirectory.from_config(config)
    assert {script.revision for script in scripts.walk_revisions()} == KNOWN
    assert scripts.get_heads() == [NEWEST]


async def test_preparing_twice_keeps_the_data(tmp_path):
    db = sqlite_at(tmp_path / "podium.db")
    await prepare(db)
    async with db.write() as session:
        session.add(models.Conversation(user_id="local", title="Kept"))
    await prepare(db)
    async with db.read() as session:
        assert await session.scalar(select(models.Conversation.title)) == "Kept"
    await db.close()


async def test_the_database_file_is_private(tmp_path):
    db = sqlite_at(tmp_path / "podium.db")
    await prepare(db)
    await db.close()
    assert (tmp_path / "podium.db").stat().st_mode & 0o077 == 0


async def test_data_from_a_newer_podium_is_refused_and_left_alone(tmp_path):
    db = sqlite_at(tmp_path / "podium.db")
    await prepare(db)
    async with db.write() as session:
        await session.execute(text("UPDATE alembic_version SET version_num = 'ffffffffffff'"))
    with pytest.raises(NewerDatabase, match="Update Podium"):
        await prepare(db)
    async with db.read() as session:
        assert await session.scalar(text("SELECT version_num FROM alembic_version")) == "ffffffffffff"
    await db.close()


async def test_a_database_that_belongs_to_another_app_is_refused(tmp_path):
    db = sqlite_at(tmp_path / "podium.db")
    async with db.writer.begin() as connection:
        await connection.execute(text("CREATE TABLE users (id INTEGER)"))
    with pytest.raises(OtherDatabase, match="users"):
        await prepare(db)
    await db.close()


async def test_a_backup_holds_what_was_just_written(tmp_path):
    db = sqlite_at(tmp_path / "podium.db")
    await prepare(db)
    async with db.write() as session:
        session.add(models.Conversation(user_id="local", title="Safe"))
    copy = back_up(tmp_path / "podium.db", "before-upgrade")
    await db.close()
    assert copy.stat().st_mode & 0o077 == 0
    restored = sqlite_at(copy)
    async with restored.read() as session:
        assert await session.scalar(select(models.Conversation.title)) == "Safe"
    await restored.close()


async def old_database(url) -> Database:
    """A database as the hosted Podium left it, with one of everything."""
    db = Database(url)

    def upgrade(connection):
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        config.attributes["connection"] = connection
        command.upgrade(config, OLD_HEAD)

    async with db.writer.begin() as connection:
        await connection.run_sync(upgrade)
        for table, rows in OLD_ROWS.items():
            for row in rows:
                names = ", ".join(row)
                values = ", ".join(f"CAST(:{name} AS {CASTS[name]})" if name in CASTS else f":{name}" for name in row)
                await connection.execute(text(f"INSERT INTO {table} ({names}) VALUES ({values})"), row)
    return db


CASTS = {"embedding": "vector", "tool_calls": "jsonb"}
USER, CHAT, EMPTY_CHAT, DOCUMENT, MEMORY, KEY = (uuid.UUID(int=number) for number in range(1, 7))
SENT, SEARCHED, FOUND, ANSWERED, SENT_AGAIN = (uuid.UUID(int=number) for number in range(11, 16))
VECTOR = [0.5, -0.25, 0.125] + [0.0] * 1533


def at(minute: int) -> datetime:
    return datetime(2026, 5, 1, 12, minute)


def old_message(id, minute, role, content, **values) -> dict:
    return {"id": id, "conversation_id": CHAT, "user_id": "user_abc", "role": role, "content": content} | {
        "created_at": at(minute),
        **values,
    }


OLD_ROWS = {
    "users": [{"id": USER, "clerk_id": "user_abc", "email": "a@example.com", "created_at": at(0), "is_guest": False}],
    "api_keys": [
        {"id": KEY, "user_id": USER, "provider": "anthropic", "encrypted_key": b"sealed", "key_hint": "...9xyz"}
        | {"is_active": True, "created_at": at(1)},
        {"id": uuid.UUID(int=21), "user_id": USER, "provider": "ollama", "encrypted_key": b"url", "key_hint": "...1434"}
        | {"is_active": True, "created_at": at(1)},
        {"id": uuid.UUID(int=22), "user_id": USER, "provider": "openai", "encrypted_key": b"old", "key_hint": "...0000"}
        | {"is_active": False, "created_at": at(1)},
    ],
    "documents": [
        {"id": DOCUMENT, "user_id": "user_abc", "filename": "lease.pdf", "storage_path": "user_abc/lease.pdf"}
        | {"status": "ready", "page_count": 3, "created_at": at(2)}
    ],
    "chunks": [
        {"id": uuid.UUID(int=31 + index), "document_id": DOCUMENT, "user_id": "user_abc", "content": content}
        | {"chunk_index": index, "embedding": json.dumps(VECTOR)}
        for index, content in enumerate(["The notice period is sixty days.", "Pets need consent."])
    ],
    "conversations": [
        {"id": CHAT, "user_id": "user_abc", "title": "Lease", "created_at": at(3)},
        {"id": EMPTY_CHAT, "user_id": "user_abc", "title": None, "created_at": at(4)},
    ],
    "messages": [
        old_message(SENT, 5, "user", "How long is the notice period?"),
        old_message(
            SEARCHED,
            6,
            "assistant",
            "Let me look.",
            tool_calls=json.dumps(
                [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "document_search", "arguments": '{"query": "notice"}'},
                    }
                ]
            ),
        ),
        old_message(FOUND, 7, "tool", "sixty days", tool_call_id="call_1"),
        old_message(ANSWERED, 8, "assistant", "Sixty days."),
        old_message(SENT_AGAIN, 9, "user", "Thanks"),
    ],
    "memories": [
        {"id": MEMORY, "user_id": "user_abc", "category": "fact", "content": "Rents a flat"}
        | {"embedding": json.dumps(VECTOR), "source_conversation_id": CHAT, "is_active": True, "edited_by_user": False}
    ],
}


@pytest.fixture
async def carried_over(postgres_url):
    db = await old_database(postgres_url)
    await prepare(db)
    yield db
    await db.close()


@needs_postgres
async def test_an_old_reply_with_its_tool_rows_becomes_one_message(carried_over):
    async with carried_over.read() as session:
        messages = list(await session.scalars(select(models.Message).order_by(models.Message.seq)))
    assert [(message.id, message.parent_id) for message in messages] == [
        (SENT, None),
        (SEARCHED, SENT),
        (SENT_AGAIN, SEARCHED),
    ]
    reply = messages[1]
    assert reply.content == "Let me look.\n\nSixty days."
    assert reply.parts == [
        {"type": "text", "text": "Let me look.", "step": 0},
        {"type": "tool", "id": "call_1", "name": "search_files", "input": {"query": "notice"}}
        | {"status": "done", "output": "sixty days", "step": 0},
        {"type": "text", "text": "Sixty days.", "step": 1},
    ]
    assert messages[0].parts == [{"type": "text", "text": "How long is the notice period?"}]


@needs_postgres
async def test_old_chats_open_at_their_last_message_and_keep_their_order(carried_over):
    async with carried_over.read() as session:
        chats = {chat.id: chat for chat in await session.scalars(select(models.Conversation))}
    assert chats[CHAT].leaf_id == SENT_AGAIN
    assert chats[CHAT].updated_at.replace(tzinfo=None) == at(9)
    assert chats[EMPTY_CHAT].leaf_id is None
    assert chats[EMPTY_CHAT].updated_at.replace(tzinfo=None) == at(4)


@needs_postgres
async def test_old_files_and_memories_keep_their_vectors(carried_over):
    expected = struct.pack("<1536f", *VECTOR)
    async with carried_over.read() as session:
        file = await session.get(models.File, DOCUMENT)
        chunks = list(await session.scalars(select(models.Chunk).order_by(models.Chunk.chunk_index)))
        memory = await session.get(models.Memory, MEMORY)
    assert (file.name, file.kind, file.page_count) == ("lease.pdf", "pdf", 3)
    assert file.status == "processing", "nobody kept its text, so it is read again"
    assert [chunk.content for chunk in chunks] == ["The notice period is sixty days.", "Pets need consent."]
    assert {chunk.embedding for chunk in chunks} == {memory.embedding} == {expected}
    assert chunks[0].embedding_model == memory.embedding_model == "openai/text-embedding-3-small"


@needs_postgres
async def test_old_keys_become_connections_and_replaced_keys_are_dropped(carried_over):
    async with carried_over.read() as session:
        connections = {row.preset: row for row in await session.scalars(select(models.Connection))}
    assert set(connections) == {"anthropic", "ollama"}
    assert connections["anthropic"].user_id == "user_abc"
    assert connections["anthropic"].key_cipher == b"sealed"
    assert connections["anthropic"].key_hint == "9xyz"
    assert connections["ollama"].key_cipher is None


@needs_postgres
async def test_old_chats_and_files_can_be_searched(carried_over):
    async with carried_over.read() as session:
        assert [hit.message_id for hit in await find_messages(session, "user_abc", "sixty")] == [SEARCHED]
        assert [hit.file_id for hit in await find_chunks(session, "user_abc", "notice", [DOCUMENT])] == [DOCUMENT]


@needs_postgres
async def test_a_carried_over_database_has_the_same_tables_as_a_new_one(carried_over):
    def differences(connection):
        from alembic.autogenerate import compare_metadata

        context = MigrationContext.configure(connection, opts={"compare_type": True, "compare_server_default": True})
        return [
            change
            for change in compare_metadata(context, Base.metadata)
            # Alembic does not know the full-text indexes, which are written by hand in app/search.py.
            if not (change[0] == "remove_index" and change[1].name.endswith("_fts"))
        ]

    async with carried_over.writer.connect() as connection:
        assert await connection.run_sync(differences) == []


@needs_postgres
async def test_a_carried_over_database_searches_the_same_way_as_a_new_one(carried_over):
    indexes = text("SELECT indexname, indexdef FROM pg_indexes WHERE indexname LIKE '%\\_fts' ORDER BY indexname")
    async with carried_over.read() as session:
        old = (await session.execute(indexes)).all()
    async with empty_postgres() as url:
        new = Database(url)
        await prepare(new)
        async with new.read() as session:
            assert (await session.execute(indexes)).all() == old
        await new.close()


@needs_postgres
async def test_old_calls_with_values_that_postgres_refuses_do_not_stop_the_upgrade(postgres_url, monkeypatch):
    arguments = ['{"code": "a\\u0000b"}', '{"n": NaN}', '{"s": "\\ud83d"}', "[1]", "{broken"]
    calls = [{"id": str(index), "function": {"name": "x", "arguments": text}} for index, text in enumerate(arguments)]
    odd = old_message(SENT_AGAIN, 9, "assistant", "", tool_calls=json.dumps(calls))
    monkeypatch.setitem(OLD_ROWS, "messages", [odd])
    db = await old_database(postgres_url)
    await prepare(db)
    async with db.read() as session:
        parts = await session.scalar(select(models.Message.parts))
    assert [part["input"] for part in parts] == [{"code": "ab"}, {"n": None}, {"s": "\ufffd"}, {}, {}]
    await db.close()


@needs_postgres
async def test_old_results_of_calls_that_share_an_id_go_to_each_in_turn(postgres_url, monkeypatch):
    calls = [{"id": "call_0", "function": {"name": "x", "arguments": "{}"}}] * 2
    rows = [
        old_message(SEARCHED, 6, "assistant", "", tool_calls=json.dumps(calls)),
        old_message(FOUND, 7, "tool", "first", tool_call_id="call_0"),
        old_message(ANSWERED, 8, "tool", "second", tool_call_id="call_0"),
    ]
    monkeypatch.setitem(OLD_ROWS, "messages", rows)
    db = await old_database(postgres_url)
    await prepare(db)
    async with db.read() as session:
        parts = await session.scalar(select(models.Message.parts))
    assert [part["output"] for part in parts] == ["first", "second"]
    await db.close()


@needs_postgres
async def test_a_failed_upgrade_leaves_the_old_tables_untouched(postgres_url, monkeypatch):
    db = await old_database(postgres_url)

    def fail_at_the_end(connection):
        schema_upgrade(connection)
        raise RuntimeError("power cut")

    schema_upgrade = schema._upgrade
    monkeypatch.setattr(schema, "_upgrade", fail_at_the_end)
    with pytest.raises(RuntimeError, match="power cut"):
        await prepare(db)
    async with db.read() as session:
        assert await session.scalar(text("SELECT version_num FROM alembic_version")) == OLD_HEAD
        assert await session.scalar(text("SELECT count(*) FROM messages WHERE role = 'tool'")) == 1
    await db.close()


def rebuild_chats(connection):
    """What Alembic does on SQLite for almost any change of a column."""
    with Operations(MigrationContext.configure(connection)).batch_alter_table("conversations", recreate="always"):
        pass


@pytest.fixture
async def one_message(tmp_path):
    """A SQLite database of an older version with a chat and its message."""
    db = sqlite_at(tmp_path / "podium.db")
    await prepare(db)
    async with db.write() as session:
        chat = models.Conversation(user_id="local", title="Kept")
        session.add(chat)
        await session.flush()
        session.add(models.Message(conversation_id=chat.id, user_id="local", role="user", content="hello"))
        await session.execute(text("UPDATE alembic_version SET version_num = :old"), {"old": OLD_HEAD})
    yield db
    await db.close()


async def test_an_upgrade_that_rebuilds_a_table_keeps_what_points_to_it(one_message, monkeypatch):
    monkeypatch.setattr(schema, "_upgrade", rebuild_chats)
    await prepare(one_message)
    async with one_message.write() as session:
        assert await session.scalar(select(models.Message.content)) == "hello"
        assert await session.scalar(text("PRAGMA foreign_keys")) == 1


async def test_an_upgrade_that_loses_a_row_others_point_to_is_undone(one_message, monkeypatch):
    monkeypatch.setattr(schema, "_upgrade", lambda connection: connection.execute(text("DELETE FROM conversations")))
    with pytest.raises(RuntimeError, match="point nowhere"):
        await prepare(one_message)
    async with one_message.read() as session:
        assert await session.scalar(select(models.Conversation.title)) == "Kept"


@needs_postgres
async def test_several_copies_can_start_on_an_empty_database_at_once(postgres_url):
    copies = [Database(postgres_url) for _ in range(4)]
    await asyncio.gather(*(prepare(db) for db in copies))
    async with copies[0].read() as session:
        assert list(await session.scalars(text("SELECT version_num FROM alembic_version"))) == [NEWEST]
    for db in copies:
        await db.close()


def test_the_carry_over_sql_never_names_a_person():
    """The migration ships in a public repository."""
    source = next(MIGRATIONS.glob(f"versions/{NEWEST}_*.py")).read_text()
    assert not re.search(r"[\w.]+@[\w.]+\.\w+", source)
