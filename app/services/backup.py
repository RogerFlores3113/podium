"""Everything of a Podium on this computer in one file, and the way back.

A backup can be made while Podium runs. Restoring needs it closed, checks and upgrades the whole backup
beside the data, and only then puts it in place. What was there before is moved aside and never deleted.
"""

import asyncio
import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from filelock import FileLock, Timeout

from app import schema
from app.db import Database, now
from app.paths import private_dir, private_file

FORMAT, VERSION = "podium-backup", 1
ABOUT, DATABASE, KEY, FILES = "backup.json", "podium.db", "app.key", "files"
_STORED = re.compile(r"files/[0-9a-f]{2}/[0-9a-f]{64}")  # the storage names contents by their hash

NO_BACKUP = "This is not a Podium backup, or it is damaged. Choose a file that podium backup made."
INCOMPLETE = "This backup is damaged or not complete. Nothing was changed. Try another backup."
TOO_NEW = "This backup was made by a newer Podium. Update Podium, then restore it again."
RUNNING = "Podium is running. Close it, then restore the backup again."
IN_USE = (
    "Your chats are open in another program, for example in an app that is connected to Podium. "
    "Close it, then restore the backup again."
)
NOTHING = "There is nothing to back up yet. Start Podium first."
DAMAGED = (
    "The database is damaged, so a backup of it could not be restored. "
    "Copy the whole data folder to a safe place, then restore an earlier backup."
)
NO_KEY = "This Podium has no file app.key to put into the backup. Make the backup without it."


class BackupProblem(Exception):
    """The message is a sentence for the person."""


# ---- saving ----


def save(data_dir: Path, target: Path, with_key: bool = False) -> Path:
    """Write a backup and return where it is. `target` is a new file, or a folder to put one into.

    Saved keys can only be read with the key file. Whoever finds a backup that has it can use them all,
    so it is left out unless the person wants it.
    """
    if target.is_dir():
        target /= f"podium-backup-{datetime.now():%Y-%m-%d-%H%M%S}.zip"
    if target.exists():
        raise BackupProblem(f"{target} exists already. Choose another name.")
    if not target.parent.is_dir():
        raise BackupProblem(f"There is no folder {target.parent}. Make it first, or choose another one.")
    if with_key and not (data_dir / KEY).exists():
        raise BackupProblem(NO_KEY)
    packing = {"compression": zipfile.ZIP_DEFLATED, "strict_timestamps": False}
    with _new_file(target) as draft, zipfile.ZipFile(draft, "w", **packing) as package:
        _add_database(package, data_dir)
        if with_key:
            package.write(data_dir / KEY, KEY)
        about = {"format": FORMAT, "version": VERSION, "made_at": now().isoformat()}
        package.writestr(ABOUT, json.dumps(about | {"files": _add_files(package, data_dir)}))
    return target


@contextmanager
def _new_file(target: Path) -> Iterator[BinaryIO]:
    """It has its name only when it is whole. A crash can leave a draft, never half a backup."""
    draft = private_file(target.with_name(f"{target.name}.partial"))
    try:
        with draft.open("wb") as file:
            yield file
            file.flush()
            os.fsync(file.fileno())
        os.replace(draft, target)
    finally:
        draft.unlink(missing_ok=True)


def _add_database(package: zipfile.ZipFile, data_dir: Path) -> None:
    """A copy of one moment. It is made in the data folder, where nobody else can read it."""
    database = data_dir / DATABASE
    if not database.exists():
        raise BackupProblem(NOTHING)
    with tempfile.TemporaryDirectory(prefix=".backup-", dir=data_dir) as folder:
        copy = private_file(Path(folder) / DATABASE)
        try:
            with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(copy)) as target:
                source.backup(target)
                target.execute("PRAGMA journal_mode = DELETE")  # so that one file is all of it
                tables = target.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        except sqlite3.OperationalError as error:  # a full disk, for example
            raise BackupProblem(f"Podium could not copy the database: {error}.") from error
        except sqlite3.DatabaseError as error:
            raise BackupProblem(DAMAGED) from error
        if not tables:
            raise BackupProblem(NOTHING)
        if not _is_whole(copy):
            raise BackupProblem(DAMAGED)
        package.write(copy, DATABASE)


def _add_files(package: zipfile.ZipFile, data_dir: Path) -> int:
    """How many there are. They come after the database, so what was added in between does no harm."""
    count = 0
    for name in _stored_files(data_dir):
        try:
            package.write(data_dir / name, name, zipfile.ZIP_STORED)  # most are pictures and PDFs, packed already
        except FileNotFoundError:  # deleted a moment ago
            continue
        count += 1
    return count


def _stored_files(data_dir: Path) -> list[str]:
    """Without the drafts of files that are being stored right now."""
    names = (path.relative_to(data_dir).as_posix() for path in data_dir.glob(f"{FILES}/*/*"))
    return sorted(filter(_STORED.fullmatch, names))


def _is_whole(database: Path) -> bool:
    try:
        with closing(sqlite3.connect(database)) as connection:
            return connection.execute("PRAGMA quick_check(1)").fetchall() == [("ok",)]
    except sqlite3.DatabaseError:
        return False


# ---- restoring ----


def restore(data_dir: Path, source: Path) -> Path | None:
    """Put a backup in place of the data here. Returns the folder where that data is now, if there was any."""
    if not source.is_file():
        raise BackupProblem(f"There is no file {source}.")
    private_dir(data_dir)
    try:
        with (
            FileLock(data_dir / "podium.lock").acquire(blocking=False),
            tempfile.TemporaryDirectory(prefix=".restore-", dir=data_dir) as folder,
        ):
            staged = Path(folder)
            _unpack(source, staged)
            _bring_up_to_date(staged / DATABASE)
            _let_go_of(data_dir / DATABASE)
            return _exchange(data_dir, staged)
    except Timeout:
        raise BackupProblem(RUNNING) from None


def _unpack(source: Path, folder: Path) -> None:
    """Everything a backup can have, and nothing else that is in the zip."""
    try:
        package = zipfile.ZipFile(source)
    except zipfile.BadZipFile:
        raise BackupProblem(NO_BACKUP) from None
    private_dir(folder / FILES)
    try:
        with package:
            files = _checked_files(package)
            for name in (DATABASE, *files, *({KEY} & set(package.namelist()))):
                _unpack_one(package, name, folder / name)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError):  # the last one: a zip with a password
        raise BackupProblem(INCOMPLETE) from None
    if not _is_whole(folder / DATABASE):
        raise BackupProblem(INCOMPLETE)


def _checked_files(package: zipfile.ZipFile) -> list[str]:
    """The names of the stored contents, once it is clear that this is a whole backup."""
    names = set(package.namelist())
    if ABOUT not in names:
        raise BackupProblem(NO_BACKUP)
    try:
        about = json.loads(package.read(ABOUT))
        known, count = about["format"] == FORMAT, about["files"]
        newer = about["version"] > VERSION
    except (ValueError, KeyError, TypeError):
        raise BackupProblem(NO_BACKUP) from None
    if not known:
        raise BackupProblem(NO_BACKUP)
    if newer:
        raise BackupProblem(TOO_NEW)
    files = [name for name in sorted(names) if _STORED.fullmatch(name)]
    if DATABASE not in names or len(files) != count:
        raise BackupProblem(INCOMPLETE)
    return files


def _unpack_one(package: zipfile.ZipFile, name: str, target: Path) -> None:
    """The zip has a checksum of everything in it, so contents that changed on the way raise BadZipFile."""
    private_dir(target.parent)
    with package.open(name) as packed, private_file(target).open("wb") as file:
        shutil.copyfileobj(packed, file, 1024 * 1024)


def _bring_up_to_date(database: Path) -> None:
    """Now, so that an upgrade that fails is known before anything here has changed."""

    async def prepare() -> None:
        db = Database(f"sqlite+aiosqlite:///{database}")
        try:
            await schema.prepare(db)
        finally:
            await db.close()

    try:
        asyncio.run(prepare())
    except schema.NewerDatabase:
        raise BackupProblem(TOO_NEW) from None
    except schema.OtherDatabase:
        raise BackupProblem(NO_BACKUP) from None


def _let_go_of(database: Path) -> None:
    """`podium mcp` also works on the database, and would go on with the one that is moved aside.

    SQLite only leaves its write-ahead mode when nobody else has the database open.
    """
    if not database.exists():
        return
    try:
        with closing(sqlite3.connect(database, timeout=1)) as connection:
            connection.execute("PRAGMA journal_mode = DELETE")
    except sqlite3.DatabaseError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
            raise BackupProblem(IN_USE) from None
        # Any other fault is one of the data here, and that is what a backup is for.


def _exchange(data_dir: Path, staged: Path) -> Path | None:
    """All of it, or nothing."""
    new = [name for name in (FILES, KEY, DATABASE) if (staged / name).exists()]
    old = [name for name in (*new, f"{DATABASE}-wal", f"{DATABASE}-shm") if (data_dir / name).exists()]
    aside = None
    if old:
        backups = private_dir(data_dir / "backups")
        aside = Path(tempfile.mkdtemp(prefix=f"before-restore-{datetime.now():%Y%m%d-%H%M%S}-", dir=backups))
    moves = [(data_dir / name, aside / name) for name in old] + [(staged / name, data_dir / name) for name in new]
    done = []
    try:
        for source, target in moves:
            os.replace(source, target)
            done.append((source, target))
    except OSError:
        for source, target in reversed(done):
            os.replace(target, source)
        if aside:
            aside.rmdir()
        raise
    return aside
