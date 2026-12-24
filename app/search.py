"""Full-text search over messages and file passages.

The database keeps the index current by itself: FTS5 with triggers on SQLite, a GIN index on
Postgres. A reply that is still being written enters the index once, when it is finished.
"""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import DDL, event, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, Message

HIT_START, HIT_END = "\x02", "\x03"  # around each matched word in a snippet; the client makes them visible
_WORD = re.compile(r"\w+")
_POSTGRES_VECTOR = "to_tsvector('simple', left({row}content, 200000))"  # a tsvector may not exceed 1 MB


def _sqlite_index(table: str, key: str, *, changes: str, belongs: str = "true") -> list[str]:
    """An index over `content`. `belongs` says which rows are in it, written for a row named {row}."""
    remove = (
        f"INSERT INTO {table}_fts({table}_fts, rowid, content) "
        f"SELECT 'delete', old.{key}, old.content WHERE {belongs.format(row='old')};"
    )
    add = f"INSERT INTO {table}_fts(rowid, content) SELECT new.{key}, new.content WHERE {belongs.format(row='new')};"
    return [
        f"CREATE VIRTUAL TABLE {table}_fts USING fts5(content, content='{table}', content_rowid='{key}', "
        "tokenize='unicode61 remove_diacritics 2', prefix='2 3')",
        f"CREATE TRIGGER {table}_fts_insert AFTER INSERT ON {table} BEGIN {add} END",
        f"CREATE TRIGGER {table}_fts_delete AFTER DELETE ON {table} BEGIN {remove} END",
        # One trigger for both steps: SQLite does not promise an order between two.
        f"CREATE TRIGGER {table}_fts_update AFTER UPDATE OF {changes} ON {table} BEGIN {remove} {add} END",
    ]


SQLITE_INDEXES = [
    *_sqlite_index("messages", "seq", changes="content, status", belongs="{row}.status <> 'running'"),
    *_sqlite_index("chunks", "id", changes="content"),
]
POSTGRES_INDEXES = [
    f"CREATE INDEX ix_messages_fts ON messages USING gin ({_POSTGRES_VECTOR.format(row='')}) WHERE status <> 'running'",
    f"CREATE INDEX ix_chunks_fts ON chunks USING gin ({_POSTGRES_VECTOR.format(row='')})",
]


def _attach(statements: list[str], dialect: str) -> None:
    for statement in statements:
        table = Message.__table__ if "messages" in statement else Chunk.__table__
        event.listen(table, "after_create", DDL(statement).execute_if(dialect=dialect))


_attach(SQLITE_INDEXES, "sqlite")
_attach(POSTGRES_INDEXES, "postgresql")


@dataclass(frozen=True, slots=True)
class MessageHit:
    message_id: uuid.UUID
    conversation_id: uuid.UUID
    snippet: str


@dataclass(frozen=True, slots=True)
class ChunkHit:
    chunk_id: int
    file_id: uuid.UUID
    score: float


def _query(typed: str, dialect: str, *, any_word: bool) -> str:
    """Every word, and the last one as a beginning. Quoting makes each operator plain text."""
    words = _WORD.findall(typed)
    if not words:
        return ""
    if dialect == "sqlite":
        terms = [f'"{word}"' for word in words]
        terms[-1] += "*"
        return (" OR " if any_word else " ").join(terms)
    terms = [f"'{word}'" for word in words]
    terms[-1] += ":*"
    return (" | " if any_word else " & ").join(terms)


_FIND_MESSAGES = {
    "sqlite": """
        SELECT m.id, m.conversation_id, snippet(messages_fts, 0, char(2), char(3), '…', 14) AS snippet
        FROM (
            SELECT f.rowid AS seq, {score} AS score
            FROM messages_fts f
            JOIN messages m ON m.seq = f.rowid
            JOIN conversations c ON c.id = m.conversation_id
            WHERE messages_fts MATCH :query AND c.user_id = :user_id AND NOT c.temporary
            ORDER BY {order} LIMIT :limit
        ) best
        JOIN messages_fts ON messages_fts.rowid = best.seq AND messages_fts MATCH :query
        JOIN messages m ON m.seq = best.seq
        ORDER BY best.score
    """,
    # Ranking reads every match again, so only the newest 1,000 are ranked. A common word has far more.
    "postgresql": f"""
        WITH typed AS (SELECT to_tsquery('simple', :query) AS query),
        recent AS MATERIALIZED (
            SELECT m.id, m.conversation_id, m.seq, left(m.content, 200000) AS content
            FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE {_POSTGRES_VECTOR.format(row="m.")} @@ to_tsquery('simple', :query) AND m.status <> 'running'
              AND c.user_id = :user_id AND NOT c.temporary
            ORDER BY m.seq DESC LIMIT 1000
        ),
        best AS (
            SELECT recent.*, ts_rank_cd(to_tsvector('simple', content), typed.query, 1) AS score
            FROM recent, typed ORDER BY score DESC, seq DESC LIMIT :limit
        )
        SELECT best.id, best.conversation_id,
               ts_headline('simple', best.content, typed.query,
                   'StartSel=' || chr(2) || ', StopSel=' || chr(3) || ', MaxWords=14, MinWords=7') AS snippet
        FROM best, typed ORDER BY best.score DESC, best.seq DESC
    """,
}


async def find_messages(session: AsyncSession, user_id: str, typed: str, limit: int = 30) -> list[MessageHit]:
    """Messages that contain every typed word, best first. The last word may still be unfinished."""
    dialect = session.get_bind().dialect.name
    query = _query(typed, dialect, any_word=False)
    if not query:
        return []
    # One or two letters match most of the history. Newest first avoids ranking all of it, and only the
    # plain row number lets the index stop after the first few.
    score, order = ("-m.seq", "f.rowid DESC") if len(typed.strip()) < 3 else ("f.rank", "f.rank")
    statement = text(_FIND_MESSAGES[dialect].replace("{score}", score).replace("{order}", order))
    rows = await session.execute(statement, {"query": query, "user_id": user_id, "limit": limit})
    return [MessageHit(_uuid(row.id), _uuid(row.conversation_id), row.snippet) for row in rows]


_FIND_CHUNKS = {
    "sqlite": """
        SELECT c.id, c.file_id, -f.rank AS score
        FROM chunks_fts f JOIN chunks c ON c.id = f.rowid
        WHERE chunks_fts MATCH :query AND c.user_id = :user_id
        ORDER BY f.rank LIMIT :limit
    """,
    "postgresql": f"""
        SELECT c.id, c.file_id, ts_rank_cd({_POSTGRES_VECTOR.format(row="c.")}, typed.query, 1) AS score
        FROM (SELECT to_tsquery('simple', :query) AS query) typed, chunks c
        WHERE {_POSTGRES_VECTOR.format(row="c.")} @@ typed.query AND c.user_id = :user_id
        ORDER BY score DESC LIMIT :limit
    """,
}


async def find_chunks(session: AsyncSession, user_id: str, question: str, limit: int = 200) -> list[ChunkHit]:
    """File passages that contain any word of a question, best first."""
    dialect = session.get_bind().dialect.name
    query = _query(question, dialect, any_word=True)
    if not query:
        return []
    rows = await session.execute(text(_FIND_CHUNKS[dialect]), {"query": query, "user_id": user_id, "limit": limit})
    return [ChunkHit(row.id, _uuid(row.file_id), row.score) for row in rows]


def _uuid(value: str | uuid.UUID) -> uuid.UUID:
    """Hand-written SQL returns ids the way each database stores them."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(value)
