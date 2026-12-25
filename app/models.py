"""Tables. `user_id` is "local" on a personal computer, else the sign-in provider's id."""

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, ForeignKey, Index, LargeBinary, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, RowNumber, new_id, now

LOCAL_USER = "local"


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=new_id)


def _owner(**options) -> Mapped[str]:
    return mapped_column(String(100), **options)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = _id()
    clerk_id: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(500))
    is_guest: Mapped[bool] = mapped_column(default=False, server_default="false")
    settings: Mapped[dict] = mapped_column(default=dict, server_default="{}")
    replies_asked: Mapped[int] = mapped_column(default=0, server_default="0")  # by a guest, who can have only so many
    created_at: Mapped[datetime] = mapped_column(default=now)


class Connection(Base):
    """A place that serves models: a provider with a key, a local runtime, or any address."""

    __tablename__ = "connections"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner(index=True)
    name: Mapped[str] = mapped_column(String(100))
    preset: Mapped[str] = mapped_column(String(50))
    protocol: Mapped[str] = mapped_column(String(30))
    base_url: Mapped[str] = mapped_column(String(1000))
    key_cipher: Mapped[bytes | None] = mapped_column(LargeBinary)
    key_hint: Mapped[str] = mapped_column(String(10), default="", server_default="")
    key_env: Mapped[str | None] = mapped_column(String(100))  # the key is read from this variable instead
    headers_cipher: Mapped[bytes | None] = mapped_column(LargeBinary)
    options: Mapped[dict] = mapped_column(default=dict, server_default="{}")
    models: Mapped[list] = mapped_column(default=list, server_default="[]")  # the last good model list
    models_at: Mapped[datetime | None]
    quirks: Mapped[dict] = mapped_column(default=dict, server_default="{}")  # fields a model turned out to refuse
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    last_error: Mapped[dict | None]
    position: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(default=now)


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner(index=True)
    name: Mapped[str] = mapped_column(String(200))
    instructions: Mapped[str] = mapped_column(Text, default="", server_default="")
    settings: Mapped[dict] = mapped_column(default=dict, server_default="{}")
    pinned_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Import(Base):
    """One imported file. Removing it removes the chats that came with it."""

    __tablename__ = "imports"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner(index=True)
    source: Mapped[str] = mapped_column(String(30))
    file_name: Mapped[str] = mapped_column(String(500))
    counts: Mapped[dict] = mapped_column(default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(default=now)


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_user_id_updated_at", "user_id", "updated_at"),
        UniqueConstraint("user_id", "origin", name="conversations_user_id_origin_key"),
    )

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner()
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="SET NULL"), index=True)
    title: Mapped[str | None] = mapped_column(String(500))
    named_by_user: Mapped[bool] = mapped_column(default=False, server_default="false")  # never retitle these
    settings: Mapped[dict] = mapped_column(default=dict, server_default="{}")
    leaf_id: Mapped[uuid.UUID | None]  # the last message of the branch being shown
    temporary: Mapped[bool] = mapped_column(default=False, server_default="false")
    pinned_at: Mapped[datetime | None]
    archived_at: Mapped[datetime | None]
    memories_at: Mapped[datetime | None]  # when this chat was last read for memories
    import_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("imports.id", ondelete="CASCADE"), index=True)
    origin: Mapped[str | None] = mapped_column(String(200))  # the id it had elsewhere, so imports never repeat
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Message(Base):
    """One message in a chat's tree. Editing or asking again adds a sibling with the same parent."""

    __tablename__ = "messages"

    seq: Mapped[int] = mapped_column(RowNumber, primary_key=True, autoincrement=True)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, default=new_id)
    conversation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    # Not ON DELETE CASCADE: SQLite gives up on chains of more than 1,000 messages.
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"), index=True)
    user_id: Mapped[str] = _owner()
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    status: Mapped[str] = mapped_column(String(20), default="complete", server_default="complete")
    parts: Mapped[list] = mapped_column(default=list, server_default="[]")
    content: Mapped[str] = mapped_column(Text, default="", server_default="")  # the plain text of `parts`
    model: Mapped[dict | None]
    usage: Mapped[dict | None]
    error: Mapped[dict | None]
    # What the model must see again but the reader never does.
    replay: Mapped[dict | None]  # the provider's own items: signatures, encrypted reasoning
    context: Mapped[str | None] = mapped_column(Text)  # date and memories sent along with this user message
    created_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]


class File(Base):
    __tablename__ = "files"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner(index=True)
    # Neither set: a library file that every chat can search.
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(500))
    mime: Mapped[str] = mapped_column(String(200), default="", server_default="")
    kind: Mapped[str] = mapped_column(String(20), default="other", server_default="other")
    size: Mapped[int] = mapped_column(default=0, server_default="0")
    storage_path: Mapped[str] = mapped_column(String(1000), index=True)
    status: Mapped[str] = mapped_column(String(20), default="processing", server_default="processing")
    error: Mapped[str | None] = mapped_column(String(500))
    page_count: Mapped[int | None]
    text: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=now)


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(RowNumber, primary_key=True, autoincrement=True)
    file_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("files.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = _owner(index=True)
    content: Mapped[str] = mapped_column(Text)
    chunk_index: Mapped[int]
    page: Mapped[int | None]
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    embedding_model: Mapped[str | None] = mapped_column(String(200))


class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner(index=True)
    category: Mapped[str] = mapped_column(String(20))  # fact | preference | context
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    embedding_model: Mapped[str | None] = mapped_column(String(200))
    source_conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), index=True
    )
    extra: Mapped[dict | None]
    is_active: Mapped[bool] = mapped_column(default=True, server_default="true")
    edited_by_user: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Prompt(Base):
    """Text to reuse, put into the composer with /name."""

    __tablename__ = "prompts"
    __table_args__ = (UniqueConstraint("user_id", "name", name="prompts_user_id_name_key"),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner()
    name: Mapped[str] = mapped_column(String(64))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class Skill(Base):
    """Instructions the model loads by itself when they fit. The same format as a SKILL.md folder."""

    __tablename__ = "skills"
    __table_args__ = (UniqueConstraint("user_id", "name", name="skills_user_id_name_key"),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner()
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(1024))
    body: Mapped[str] = mapped_column(Text)
    files: Mapped[dict] = mapped_column(default=dict, server_default="{}")  # other text files in the folder
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(default=now)
    updated_at: Mapped[datetime] = mapped_column(default=now)


class McpServer(Base):
    """A tool server Podium connects to: a program it starts, or an address."""

    __tablename__ = "mcp_servers"
    __table_args__ = (UniqueConstraint("user_id", "name", name="mcp_servers_user_id_name_key"),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner()
    name: Mapped[str] = mapped_column(String(64))
    command: Mapped[str | None] = mapped_column(String(1000))
    args: Mapped[list] = mapped_column(default=list, server_default="[]")
    cwd: Mapped[str | None] = mapped_column(String(1000))
    env_cipher: Mapped[bytes | None] = mapped_column(LargeBinary)
    url: Mapped[str | None] = mapped_column(String(2000))
    headers_cipher: Mapped[bytes | None] = mapped_column(LargeBinary)
    options: Mapped[dict] = mapped_column(default=dict, server_default="{}")
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    approved: Mapped[str | None] = mapped_column(String(64))  # fingerprint of the command the person agreed to run
    rules: Mapped[dict] = mapped_column(default=dict, server_default="{}")  # per tool: allow or off, for one version
    protocol: Mapped[str | None] = mapped_column(String(20))  # the version it spoke last time
    tools: Mapped[list] = mapped_column(default=list, server_default="[]")  # the tools it had last time
    created_at: Mapped[datetime] = mapped_column(default=now)


class SignIn(Base):
    """What the MCP library keeps while signing in to a server, and the tokens it gets."""

    __tablename__ = "sign_ins"

    key: Mapped[str] = mapped_column(String(300), primary_key=True)
    cipher: Mapped[bytes] = mapped_column(LargeBinary)
    expires_at: Mapped[datetime | None]


class UsageDay(Base):
    """What one model used on one day. No link to the chats, because it stays when they go."""

    __tablename__ = "usage_days"

    user_id: Mapped[str] = _owner(primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    connection_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    connection: Mapped[str] = mapped_column(String(100))  # names, for when the connection is gone
    model: Mapped[str] = mapped_column(String(200))
    replies: Mapped[int]
    input: Mapped[int] = mapped_column(BigInteger)
    output: Mapped[int] = mapped_column(BigInteger)
    cached: Mapped[int] = mapped_column(BigInteger)
    cost: Mapped[float]  # dollars
    unpriced: Mapped[int]  # replies whose price nobody knows


class ApiToken(Base):
    """Lets another app in, for example over MCP. Only a hash is kept."""

    __tablename__ = "api_tokens"

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner(index=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    hint: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(default=now)
    last_used_at: Mapped[datetime | None]


class Secret(Base):
    """A key that is not for a model, for example for web search."""

    __tablename__ = "secrets"
    __table_args__ = (UniqueConstraint("user_id", "name", name="secrets_user_id_name_key"),)

    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[str] = _owner()
    name: Mapped[str] = mapped_column(String(50))
    cipher: Mapped[bytes] = mapped_column(LargeBinary)
    hint: Mapped[str] = mapped_column(String(10), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
