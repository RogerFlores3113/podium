"""Takes everything of one account out of a Postgres database of Podium, as a file that every Podium can import.

    uv run --extra hosted python -m scripts.take_out postgresql+asyncpg://user:password@host:5432/name
    uv run --extra hosted python -m scripts.take_out postgresql+asyncpg://user:password@host:5432/name user_2abc

The first line lists the accounts and how many chats each has. The second writes "Podium export.zip", for Settings,
Your data. Nobody has to sign in for it, so it brings chats of a hosted Podium that no longer runs into one on your
own computer.

A database that the Podium before this one still uses is moved to the new layout first, and the old one cannot read
that. Give it a copy then. Uploaded files come along when S3_BUCKET_NAME says which bucket they are in.
"""

import argparse
import asyncio
import sys
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, select

from app import paths
from app.auth import Identity
from app.config import settings
from app.db import Database
from app.models import Conversation, User
from app.runtime import Runtime
from app.schema import prepare
from app.services import exports


async def run(url: str, who: str | None, target: Path) -> int:
    settings.podium_mode, settings.podium_database_url = "hosted", url  # only a hosted Podium looks into S3
    runtime = Runtime(port=0)
    try:
        await prepare(runtime.db)
        accounts = await _accounts(runtime.db)
        if who is None:
            for _, name, chats in accounts:
                print(f"{name}  {chats} {'chat' if chats == 1 else 'chats'}")
            return 0
        found = next((id for id, name, _ in accounts if who.lower() in (id.lower(), name.lower())), None)
        if found is None:
            return _refused(f"Nobody is called {who} there. Leave the name out to see who is.")
        file = _new_file(target)
        if file is None:
            return _refused(f"There is a file {target} already. Move it away first.")
        with file:
            async for piece in exports.everything(runtime, Identity(found)):
                file.write(piece)
        print(f"{target} is ready. Import it in Podium, in Settings, Your data.")
        return 0
    finally:
        await runtime.http.aclose()
        await runtime.web.aclose()
        await runtime.db.close()


def _refused(why: str) -> int:
    print(why, file=sys.stderr)
    return 1


def _new_file(target: Path) -> BinaryIO | None:
    """One that only its owner can read. None when there is a file already."""
    return None if target.exists() else paths.private_file(target).open("wb")


async def _accounts(db: Database) -> list[tuple[str, str, int]]:
    """The id of everyone who is no guest, what to call them, and in how many chats something was said."""
    chats = func.count(Conversation.leaf_id)
    wanted = (
        select(User.clerk_id, func.coalesce(User.email, User.clerk_id), chats)
        .join(Conversation, Conversation.user_id == User.clerk_id, isouter=True)
        .where(~User.is_guest)
        .group_by(User.id)
        .order_by(chats.desc())
    )
    async with db.read() as session:
        return [tuple(row) for row in await session.execute(wanted)]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("database", help="where the database is")
    parser.add_argument("account", nargs="?", help="an email address or the id of an account")
    parser.add_argument("--to", type=Path, default=Path("Podium export.zip"), help="the file to write")
    given = parser.parse_args()
    raise SystemExit(asyncio.run(run(given.database, given.account, given.to)))
