"""Full-text search over messages and file passages.

The database keeps the index current by itself: FTS5 with triggers on SQLite, a GIN index on
Postgres. A reply that is still being written enters the index once, when it is finished.
"""

import json
import unicodedata
import uuid
from dataclasses import dataclass

from sqlalchemy import DDL, event, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Database
from app.models import Chunk, Message

HIT_START, HIT_END = "\x02", "\x03"  # around each matched word in a snippet; the client makes them visible
MOST_WORDS = 200  # of one search. Models paste whole pages, and Postgres gives up on very many.
# Postgres keeps addresses, paths, decimals and tags as one word each, so nobody would find "example" in
# example.com. With spaces instead of these signs they are words like all others, as they are on SQLite.
_JOINING = "./@_?=&#+~<>-:"
_POSTGRES_APART = f"translate({{text}}, '{_JOINING}', '{' ' * len(_JOINING)}')"
_POSTGRES_VECTOR = "to_tsvector('simple', {text})".format(  # a tsvector may not exceed 1 MB
    text=_POSTGRES_APART.format(text="left({row}content, 200000)")
)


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
    words = _words(typed)
    if not words:
        return ""
    if dialect == "sqlite":
        terms = [f'"{word}"' for word in words]
        terms[-1] += "*"
        return (" OR " if any_word else " ").join(terms)
    terms = [f"'{word}'" for word in words]
    terms[-1] += ":*"
    return (" | " if any_word else " & ").join(terms)


def _words(typed: str) -> list[str]:
    """Letters and digits with the marks that belong to them: without those, Hindi and Thai fall to pieces."""
    composed = unicodedata.normalize("NFC", typed)
    spaced = "".join(sign if sign.isalnum() or unicodedata.category(sign)[0] == "M" else " " for sign in composed)
    return [word for word in spaced.split() if any(sign.isalnum() for sign in word)][:MOST_WORDS]


# How many messages of one chat are found. More of them would hide every other chat behind one long one.
OF_ONE_CHAT = 3
_FIND_MESSAGES = {
    # The excerpts need the match again. CROSS JOIN keeps SQLite from asking the index once for every row, because
    # each answer for the beginning of a word takes as long as the whole search.
    "sqlite": """
        WITH matches AS MATERIALIZED (
            SELECT f.rowid AS seq, m.conversation_id, {score} AS score
            FROM messages_fts f
            JOIN messages m ON m.seq = f.rowid
            JOIN conversations c ON c.id = m.conversation_id
            WHERE messages_fts MATCH :query AND c.user_id = :user_id AND NOT c.temporary
            ORDER BY {order} LIMIT 1000
        ),
        placed AS (
            SELECT *, row_number() OVER (PARTITION BY conversation_id ORDER BY score) AS place FROM matches
        ),
        best AS MATERIALIZED (SELECT * FROM placed WHERE place <= :of_one_chat ORDER BY score LIMIT :limit)
        SELECT m.id, m.conversation_id, snippet(messages_fts, 0, char(2), char(3), '…', 14) AS snippet
        FROM messages_fts CROSS JOIN best ON best.seq = messages_fts.rowid JOIN messages m ON m.seq = best.seq
        WHERE messages_fts MATCH :query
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
        apart AS (SELECT recent.*, {_POSTGRES_APART.format(text="content")} AS plain FROM recent),
        ranked AS (
            SELECT apart.*, ts_rank_cd(to_tsvector('simple', plain), typed.query, 1) AS score,
                   'StartSel=' || chr(2) || ', StopSel=' || chr(3) || ', MaxWords=14, MinWords=7' AS look
            FROM apart, typed
        ),
        placed AS (
            SELECT ranked.*, row_number() OVER (PARTITION BY conversation_id ORDER BY score DESC, seq DESC) AS place
            FROM ranked
        ),
        best AS (SELECT * FROM placed WHERE place <= :of_one_chat ORDER BY score DESC, seq DESC LIMIT :limit),
        shown AS (SELECT best.*, ts_headline('simple', content, typed.query, look) AS snippet FROM best, typed)
        SELECT id, conversation_id,
               CASE WHEN strpos(snippet, chr(2)) > 0 THEN snippet  -- else the match is a part of an address
                    ELSE ts_headline('simple', plain, typed.query, look) END AS snippet
        FROM shown, typed ORDER BY score DESC, seq DESC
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
    given = {"query": query, "user_id": user_id, "limit": limit, "of_one_chat": OF_ONE_CHAT}
    rows = await session.execute(statement, given)
    return [MessageHit(_uuid(row.id), _uuid(row.conversation_id), row.snippet) for row in rows]


async def tidy(db: Database) -> None:
    """Take out what was deleted. SQLite only marks it, and until the index is written anew, the words of a
    deleted chat and their places stay in the file. A second at most, for 100,000 messages."""
    if db.is_sqlite:
        async with db.write() as session:
            for index in ("messages_fts", "chunks_fts"):
                await session.execute(text(f"INSERT INTO {index}({index}) VALUES ('optimize')"))


_FIND_CHUNKS = {
    "sqlite": """
        SELECT c.id, c.file_id, -f.rank AS score
        FROM chunks_fts f JOIN chunks c ON c.id = f.rowid
        WHERE chunks_fts MATCH :query AND c.user_id = :user_id AND c.file_id IN (SELECT value FROM json_each(:files))
        ORDER BY f.rank LIMIT :limit
    """,
    "postgresql": f"""
        SELECT c.id, c.file_id, ts_rank_cd({_POSTGRES_VECTOR.format(row="c.")}, typed.query, 1) AS score
        FROM (SELECT to_tsquery('simple', :query) AS query) typed, chunks c
        WHERE {_POSTGRES_VECTOR.format(row="c.")} @@ typed.query AND c.user_id = :user_id
              AND c.file_id = ANY(CAST(:files AS uuid[]))
        ORDER BY score DESC LIMIT :limit
    """,
}


async def find_chunks(
    session: AsyncSession, user_id: str, question: str, file_ids: list[uuid.UUID], limit: int = 100
) -> list[ChunkHit]:
    """Passages of these files that contain any word of a question, best first."""
    dialect = session.get_bind().dialect.name
    query = _query(question, dialect, any_word=True)
    if not query:
        return []
    files = json.dumps([file_id.hex for file_id in file_ids]) if dialect == "sqlite" else file_ids
    given = {"query": query, "user_id": user_id, "files": files, "limit": limit}
    rows = await session.execute(text(_FIND_CHUNKS[dialect]), given)
    return [ChunkHit(row.id, _uuid(row.file_id), row.score) for row in rows]


def _uuid(value: str | uuid.UUID) -> uuid.UUID:
    """Hand-written SQL returns ids the way each database stores them."""
    return value if isinstance(value, uuid.UUID) else uuid.UUID(value)
