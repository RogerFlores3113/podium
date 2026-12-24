"""Message trees, connections, projects and files

Revision ID: c4d8e2f6a1b3
Revises: e7f3a1b9c042
Create Date: 2026-12-24

Carries hosted data over. Runs on Postgres only: SQLite databases start at this version.

- Flat rows (user, assistant, tool) become a tree of messages made of parts.
- API keys become connections, documents become files.
- Vectors become plain bytes, labelled with the model that made them, so any model can be used next.
"""

import json
import uuid
from array import array

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from app.runs.parts import storable

revision = "c4d8e2f6a1b3"
down_revision = "e7f3a1b9c042"
branch_labels = None
depends_on = None

OLD_EMBEDDING_MODEL = "openai/text-embedding-3-small"
BATCH = 500
# The same as in app/search.py on the day of this migration.
SEARCHED = "to_tsvector('simple', translate(left(content, 200000), './@_?=&#+~<>-:', '              '))"

TOOL_NAMES = {
    "document_search": "search_files",
    "memory_search": "search_memories",
    "memory_save": "save_memory",
    "url_reader": "read_page",
    "python_executor": "run_python",
}

CONNECTIONS = {
    "openai": ("OpenAI", "openai-responses", "https://api.openai.com/v1"),
    "anthropic": ("Anthropic", "anthropic", "https://api.anthropic.com"),
    "ollama": ("Ollama", "ollama", "http://127.0.0.1:11434"),
}


def _uuid(name, *constraints, **options):
    return sa.Column(name, sa.Uuid(), *constraints, **options)


def _json(name, default=None):
    options = {"nullable": True} if default is None else {"nullable": False, "server_default": default}
    return sa.Column(name, JSONB(none_as_null=True), **options)


def _owner():
    return sa.Column("user_id", sa.String(100), nullable=False)


def _time(name, nullable=False):
    return sa.Column(name, sa.DateTime(), nullable=nullable)


def upgrade() -> None:
    _create_new_tables()
    _extend_users_and_conversations()
    _move_documents()
    _move_memories()
    _move_messages()
    _move_api_keys()


def downgrade() -> None:
    raise NotImplementedError("Edited and regenerated messages have no place in the old tables. Restore a backup.")


def _create_new_tables() -> None:
    op.create_table(
        "projects",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        _json("settings", "{}"),
        _time("pinned_at", nullable=True),
        _time("created_at"),
        _time("updated_at"),
        sa.PrimaryKeyConstraint("id", name="projects_pkey"),
    )
    op.create_index("ix_projects_user_id", "projects", ["user_id"])

    op.create_table(
        "imports",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("file_name", sa.String(500), nullable=False),
        _json("counts", "{}"),
        _time("created_at"),
        sa.PrimaryKeyConstraint("id", name="imports_pkey"),
    )
    op.create_index("ix_imports_user_id", "imports", ["user_id"])

    op.create_table(
        "connections",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("preset", sa.String(50), nullable=False),
        sa.Column("protocol", sa.String(30), nullable=False),
        sa.Column("base_url", sa.String(1000), nullable=False),
        sa.Column("key_cipher", sa.LargeBinary(), nullable=True),
        sa.Column("key_hint", sa.String(10), nullable=False, server_default=""),
        sa.Column("key_env", sa.String(100), nullable=True),
        sa.Column("headers_cipher", sa.LargeBinary(), nullable=True),
        _json("options", "{}"),
        _json("models", "[]"),
        _time("models_at", nullable=True),
        _json("quirks", "{}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        _json("last_error"),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        _time("created_at"),
        sa.PrimaryKeyConstraint("id", name="connections_pkey"),
    )
    op.create_index("ix_connections_user_id", "connections", ["user_id"])

    op.create_table(
        "prompts",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        _time("created_at"),
        _time("updated_at"),
        sa.PrimaryKeyConstraint("id", name="prompts_pkey"),
        sa.UniqueConstraint("user_id", "name", name="prompts_user_id_name_key"),
    )

    op.create_table(
        "skills",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("description", sa.String(1024), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        _json("files", "{}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        _time("created_at"),
        _time("updated_at"),
        sa.PrimaryKeyConstraint("id", name="skills_pkey"),
        sa.UniqueConstraint("user_id", "name", name="skills_user_id_name_key"),
    )

    op.create_table(
        "mcp_servers",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("command", sa.String(1000), nullable=True),
        _json("args", "[]"),
        sa.Column("cwd", sa.String(1000), nullable=True),
        sa.Column("env_cipher", sa.LargeBinary(), nullable=True),
        sa.Column("url", sa.String(2000), nullable=True),
        sa.Column("headers_cipher", sa.LargeBinary(), nullable=True),
        _json("options", "{}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("approved", sa.String(64), nullable=True),
        _json("rules", "{}"),
        sa.Column("protocol", sa.String(20), nullable=True),
        _json("tools", "[]"),
        _time("created_at"),
        sa.PrimaryKeyConstraint("id", name="mcp_servers_pkey"),
        sa.UniqueConstraint("user_id", "name", name="mcp_servers_user_id_name_key"),
    )

    op.create_table(
        "sign_ins",
        sa.Column("key", sa.String(300), nullable=False),
        sa.Column("cipher", sa.LargeBinary(), nullable=False),
        _time("expires_at", nullable=True),
        sa.PrimaryKeyConstraint("key", name="sign_ins_pkey"),
    )

    op.create_table(
        "usage_days",
        _owner(),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("connection_id", sa.String(40), nullable=False),
        sa.Column("model_id", sa.String(200), nullable=False),
        sa.Column("connection", sa.String(100), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("replies", sa.Integer(), nullable=False),
        sa.Column("input", sa.BigInteger(), nullable=False),
        sa.Column("output", sa.BigInteger(), nullable=False),
        sa.Column("cached", sa.BigInteger(), nullable=False),
        sa.Column("cost", sa.Float(), nullable=False),
        sa.Column("unpriced", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "day", "connection_id", "model_id", name="usage_days_pkey"),
    )

    op.create_table(
        "api_tokens",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("hint", sa.String(10), nullable=False),
        _time("created_at"),
        _time("last_used_at", nullable=True),
        sa.PrimaryKeyConstraint("id", name="api_tokens_pkey"),
        sa.UniqueConstraint("token_hash", name="api_tokens_token_hash_key"),
    )
    op.create_index("ix_api_tokens_user_id", "api_tokens", ["user_id"])

    op.create_table(
        "secrets",
        _uuid("id", nullable=False),
        _owner(),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("cipher", sa.LargeBinary(), nullable=False),
        sa.Column("hint", sa.String(10), nullable=False, server_default=""),
        _time("created_at"),
        sa.PrimaryKeyConstraint("id", name="secrets_pkey"),
        sa.UniqueConstraint("user_id", "name", name="secrets_user_id_name_key"),
    )


def _extend_users_and_conversations() -> None:
    op.add_column("users", _json("settings", "{}"))
    op.add_column("users", sa.Column("replies_asked", sa.Integer(), nullable=False, server_default="0"))

    op.alter_column("conversations", "user_id", type_=sa.String(100))
    for column in (
        _uuid("project_id", sa.ForeignKey("projects.id", ondelete="SET NULL", name="conversations_project_id_fkey")),
        sa.Column("named_by_user", sa.Boolean(), nullable=False, server_default="false"),
        _json("settings", "{}"),
        _uuid("leaf_id"),
        sa.Column("temporary", sa.Boolean(), nullable=False, server_default="false"),
        _time("pinned_at", nullable=True),
        _time("archived_at", nullable=True),
        _time("memories_at", nullable=True),
        _uuid("import_id", sa.ForeignKey("imports.id", ondelete="CASCADE", name="conversations_import_id_fkey")),
        sa.Column("origin", sa.String(200), nullable=True),
        _time("updated_at", nullable=True),
    ):
        op.add_column("conversations", column)
    op.execute(
        "UPDATE conversations c SET updated_at = COALESCE("
        "(SELECT max(m.created_at) FROM messages m WHERE m.conversation_id = c.id), c.created_at)"
    )
    # Their memories were already taken by the old worker.
    op.execute("UPDATE conversations SET memories_at = updated_at")
    op.alter_column("conversations", "updated_at", nullable=False)
    op.drop_index("ix_conversations_user_id", table_name="conversations")
    op.create_index("ix_conversations_user_id_updated_at", "conversations", ["user_id", "updated_at"])
    op.create_index("ix_conversations_project_id", "conversations", ["project_id"])
    op.create_index("ix_conversations_import_id", "conversations", ["import_id"])
    op.create_unique_constraint("conversations_user_id_origin_key", "conversations", ["user_id", "origin"])


def _move_documents() -> None:
    op.create_table(
        "files",
        _uuid("id", nullable=False),
        _owner(),
        _uuid(
            "conversation_id",
            sa.ForeignKey("conversations.id", ondelete="CASCADE", name="files_conversation_id_fkey"),
            nullable=True,
        ),
        _uuid(
            "project_id",
            sa.ForeignKey("projects.id", ondelete="CASCADE", name="files_project_id_fkey"),
            nullable=True,
        ),
        sa.Column("name", sa.String(500), nullable=False),
        sa.Column("mime", sa.String(200), nullable=False, server_default=""),
        sa.Column("kind", sa.String(20), nullable=False, server_default="other"),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("storage_path", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="processing"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("text", sa.Text(), nullable=True),
        _time("created_at"),
        sa.PrimaryKeyConstraint("id", name="files_pkey"),
    )
    for column in ("user_id", "conversation_id", "project_id", "storage_path"):
        op.create_index(f"ix_files_{column}", "files", [column])
    # All of them are read again, because until now nobody kept their text.
    op.execute(
        "INSERT INTO files (id, user_id, name, mime, kind, storage_path, status, page_count, created_at) "
        "SELECT id, user_id, filename, 'application/pdf', 'pdf', storage_path, 'processing', page_count, created_at "
        "FROM documents"
    )

    op.rename_table("chunks", "old_chunks")
    op.execute("ALTER INDEX chunks_pkey RENAME TO old_chunks_pkey")
    op.execute("DROP INDEX ix_chunks_embedding_hnsw, ix_chunks_user_id")
    op.create_table(
        "chunks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        _uuid("file_id", sa.ForeignKey("files.id", ondelete="CASCADE", name="chunks_file_id_fkey"), nullable=False),
        _owner(),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("embedding", sa.LargeBinary(), nullable=True),
        sa.Column("embedding_model", sa.String(200), nullable=True),
        sa.PrimaryKeyConstraint("id", name="chunks_pkey"),
    )
    insert = sa.text(
        "INSERT INTO chunks (file_id, user_id, content, chunk_index, embedding, embedding_model) "
        "VALUES (:document_id, :user_id, :content, :chunk_index, :embedding, :embedding_model)"
    )
    connection = op.get_bind()
    last = uuid.UUID(int=0)
    while rows := connection.execute(
        sa.text(
            "SELECT id, document_id, user_id, content, chunk_index, vector_send(embedding) AS embedding "
            "FROM old_chunks WHERE document_id IS NOT NULL AND id > :last ORDER BY id LIMIT :batch"
        ),
        {"batch": BATCH, "last": last},
    ).all():
        connection.execute(insert, [_with_plain_vector(row) for row in rows])
        last = rows[-1].id
    op.create_index("ix_chunks_file_id", "chunks", ["file_id"])
    op.create_index("ix_chunks_user_id", "chunks", ["user_id"])
    op.execute(f"CREATE INDEX ix_chunks_fts ON chunks USING gin ({SEARCHED})")
    op.drop_table("old_chunks")
    op.drop_table("documents")


def _with_plain_vector(row) -> dict:
    return {**row._mapping, "embedding": plain_vector(row.embedding), "embedding_model": OLD_EMBEDDING_MODEL}


def plain_vector(sent: bytes) -> bytes:
    """pgvector sends a 4-byte header, then big-endian floats. We store little-endian floats alone."""
    values = array("f")
    values.frombytes(sent[4:])
    values.byteswap()
    return values.tobytes()


def _move_memories() -> None:
    op.execute("DROP INDEX ix_memories_embedding_hnsw")
    op.alter_column("memories", "embedding", new_column_name="old_embedding")
    op.alter_column("memories", "user_id", type_=sa.String(100))
    op.alter_column("memories", "created_at", server_default=None)
    op.alter_column("memories", "updated_at", server_default=None)
    op.add_column("memories", sa.Column("embedding", sa.LargeBinary(), nullable=True))
    op.add_column("memories", sa.Column("embedding_model", sa.String(200), nullable=True))
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT id, vector_send(old_embedding) AS embedding FROM memories")).all()
    if rows:
        connection.execute(
            sa.text("UPDATE memories SET embedding = :embedding, embedding_model = :embedding_model WHERE id = :id"),
            [_with_plain_vector(row) for row in rows],
        )
    op.drop_column("memories", "old_embedding")
    op.create_index("ix_memories_source_conversation_id", "memories", ["source_conversation_id"])


def _move_messages() -> None:
    op.rename_table("messages", "old_messages")
    op.execute("ALTER INDEX messages_pkey RENAME TO old_messages_pkey")
    op.execute("ALTER TABLE old_messages RENAME CONSTRAINT messages_conversation_id_fkey TO old_messages_fkey")
    messages = op.create_table(
        "messages",
        sa.Column("seq", sa.BigInteger(), autoincrement=True, nullable=False),
        _uuid("id", nullable=False),
        _uuid(
            "conversation_id",
            sa.ForeignKey("conversations.id", ondelete="CASCADE", name="messages_conversation_id_fkey"),
            nullable=False,
        ),
        _uuid("parent_id", nullable=True),
        _owner(),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="complete"),
        _json("parts", "[]"),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        _json("model"),
        _json("usage"),
        _json("error"),
        _json("replay"),
        sa.Column("context", sa.Text(), nullable=True),
        _time("created_at"),
        _time("finished_at", nullable=True),
        sa.PrimaryKeyConstraint("seq", name="messages_pkey"),
        sa.UniqueConstraint("id", name="messages_id_key"),
        sa.ForeignKeyConstraint(["parent_id"], ["messages.id"], name="messages_parent_id_fkey"),
    )
    op.execute("CREATE INDEX ix_old_messages ON old_messages (conversation_id, created_at, id)")
    connection = op.get_bind()
    one_chat = sa.text(
        "SELECT id, conversation_id, user_id, role, content, tool_calls, tool_call_id, created_at "
        "FROM old_messages WHERE conversation_id = :id ORDER BY created_at, id"
    )
    for conversation_id in connection.scalars(sa.text("SELECT id FROM conversations")).all():
        rows = connection.execute(one_chat, {"id": conversation_id}).all()
        if folded := fold([dict(row._mapping) for row in rows]):
            connection.execute(messages.insert(), folded)
            connection.execute(
                sa.text("UPDATE conversations SET leaf_id = :leaf WHERE id = :id"),
                {"leaf": folded[-1]["id"], "id": conversation_id},
            )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"])
    op.create_index("ix_messages_parent_id", "messages", ["parent_id"])
    op.execute(f"CREATE INDEX ix_messages_fts ON messages USING gin ({SEARCHED}) WHERE status <> 'running'")
    op.drop_table("old_messages")


def fold(rows: list[dict]) -> list[dict]:
    """One chat's flat rows as a chain of messages.

    The old agent saved a reply as several rows: one per model call, each followed by a row per tool
    result. Here they become the parts of a single reply.
    """
    messages: list[dict] = []
    waiting: list[dict] = []  # tool parts of the last model call. Some servers give several calls the same id
    for row in rows:
        if row["role"] == "tool":
            if part := next((part for part in waiting if part["id"] == row["tool_call_id"]), None):
                waiting.remove(part)
                part |= {"status": "done", "output": row["content"]}
            continue
        reply = messages[-1] if messages and messages[-1]["role"] == row["role"] == "assistant" else None
        if reply is None:
            reply = {
                "id": row["id"],
                "conversation_id": row["conversation_id"],
                "parent_id": messages[-1]["id"] if messages else None,
                "user_id": row["user_id"],
                "role": row["role"],
                "status": "complete",
                "parts": [],
                "content": "",
                "created_at": row["created_at"],
                "finished_at": None,
            }
            messages.append(reply)
        if row["role"] == "user":
            reply |= {"parts": [{"type": "text", "text": row["content"]}], "content": row["content"]}
            continue
        step = reply["parts"][-1]["step"] + 1 if reply["parts"] else 0
        if row["content"]:
            reply["parts"].append({"type": "text", "text": row["content"], "step": step})
            reply["content"] = "\n\n".join(filter(None, [reply["content"], row["content"]]))
        waiting = [_tool_part(call, step) for call in row["tool_calls"] or []]
        reply["parts"] += waiting
        reply["finished_at"] = row["created_at"]
    return messages


def _tool_part(call: dict, step: int) -> dict:
    function = call.get("function") or {}
    try:
        # Until now this was one text. Taken apart, it can hold values that Postgres refuses.
        arguments = storable(json.loads(function.get("arguments") or "{}"))
    except ValueError:
        arguments = {}
    name = function.get("name") or "tool"
    return {
        "type": "tool",
        "id": call.get("id") or "",
        "name": TOOL_NAMES.get(name, name),
        "input": arguments if isinstance(arguments, dict) else {},
        "status": "error",
        "output": "The result was not saved.",
        "step": step,
    }


def _move_api_keys() -> None:
    """Keys keep their encrypted form. One whose KMS key is gone shows as "Enter the key again".

    For Ollama the old "key" was the address of the server, encrypted like the others. It cannot be read
    here, so the usual address is filled in.
    """
    connection = op.get_bind()
    rows = connection.execute(
        sa.text(
            "SELECT DISTINCT ON (k.user_id, k.provider) k.id, u.clerk_id, k.provider, k.encrypted_key, k.key_hint, "
            "k.created_at FROM api_keys k JOIN users u ON u.id = k.user_id WHERE k.is_active "
            "ORDER BY k.user_id, k.provider, k.created_at DESC"
        )
    ).all()
    for row in rows:
        if row.provider not in CONNECTIONS:
            continue
        name, protocol, base_url = CONNECTIONS[row.provider]
        takes_key = row.provider != "ollama"
        connection.execute(
            sa.text(
                "INSERT INTO connections "
                "(id, user_id, name, preset, protocol, base_url, key_cipher, key_hint, created_at) VALUES "
                "(:id, :user_id, :name, :preset, :protocol, :base_url, :key_cipher, :key_hint, :created_at)"
            ),
            {
                "id": row.id,
                "user_id": row.clerk_id,
                "name": name,
                "preset": row.provider,
                "protocol": protocol,
                "base_url": base_url,
                "key_cipher": row.encrypted_key if takes_key else None,
                "key_hint": row.key_hint.lstrip(".") if takes_key else "",
                "created_at": row.created_at,
            },
        )
    op.drop_table("api_keys")
