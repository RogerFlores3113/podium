"""One file with everything, and the way back. Only on this computer, so only on SQLite."""

import asyncio
import json
import os
import sqlite3
import stat
import sys
import zipfile
from contextlib import closing

import pytest

from app import appkey, paths, schema
from app.db import Database
from app.models import Conversation
from app.services import backup
from app.services.storage import FolderStorage


def database_of(folder) -> Database:
    return Database(f"sqlite+aiosqlite:///{folder / 'podium.db'}")


async def _fill(folder, title: str) -> None:
    db = database_of(folder)
    await schema.prepare(db)
    async with db.write() as session:
        session.add(Conversation(user_id="local", title=title))
    await db.close()


def add_chat(folder, title: str) -> None:
    asyncio.run(_fill(folder, title))


def store(folder, data: bytes) -> str:
    return FolderStorage(folder / "files")._write(data)


def titles(database) -> list[str]:
    with closing(sqlite3.connect(database)) as connection:
        return [title for (title,) in connection.execute("SELECT title FROM conversations ORDER BY title")]


@pytest.fixture
def folder():
    """The data folder of a Podium that was used and closed."""
    folder = paths.data_dir()
    add_chat(folder, "Bread")
    store(folder, b"a picture")
    appkey.app_key()
    return folder


@pytest.fixture
def saved(folder, tmp_path):
    return backup.save(folder, tmp_path / "saved.zip")


def repack(source, target, change) -> None:
    """The same zip, with each entry as `change` returns it. None leaves it out."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for name in old.namelist():
            data = change(name, old.read(name))
            if data is not None:
                new.writestr(name, data)


def everything_in(folder) -> dict[str, bytes]:
    """The lock is no data, and a try to restore makes one."""
    found = (path for path in folder.rglob("*") if path.is_file() and path.name != "podium.lock")
    return {str(path.relative_to(folder)): path.read_bytes() for path in found}


# ---- saving ----


def test_a_backup_holds_the_chats_and_the_files_but_not_the_key(folder, saved):
    with zipfile.ZipFile(saved) as package:
        assert set(package.namelist()) == {"podium.db", f"files/{store(folder, b'a picture')}", "backup.json"}
        about = json.loads(package.read("backup.json"))
    assert (about["format"], about["files"]) == ("podium-backup", 1)


def test_a_backup_has_the_key_when_it_is_asked_for(folder, tmp_path):
    saved = backup.save(folder, tmp_path / "saved.zip", with_key=True)
    with zipfile.ZipFile(saved) as package:
        assert package.read("app.key") == appkey.app_key()


def test_a_key_that_is_in_no_file_cannot_be_put_into_a_backup(folder, tmp_path):
    (folder / "app.key").unlink()
    with pytest.raises(backup.BackupProblem, match="app.key"):
        backup.save(folder, tmp_path / "saved.zip", with_key=True)
    assert not list(tmp_path.glob("*.zip*"))


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permissions")
def test_only_its_owner_can_read_a_backup(saved):
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600


async def test_a_backup_made_while_podium_writes_is_whole(tmp_path):
    folder = paths.data_dir()
    db = database_of(folder)
    await schema.prepare(db)

    async def write() -> None:
        for number in range(200):
            async with db.write() as session:
                session.add(Conversation(user_id="local", title=f"{number:03}"))

    with paths.folder_lock().acquire(blocking=False):
        writing = asyncio.create_task(write())
        saved = await asyncio.to_thread(backup.save, folder, tmp_path / "saved.zip")
        await writing
    await db.close()
    with zipfile.ZipFile(saved) as package:
        package.extract("podium.db", tmp_path)
    found = titles(tmp_path / "podium.db")
    assert found == [f"{number:03}" for number in range(len(found))]


def test_a_backup_into_a_folder_gets_a_name_with_the_date(folder, tmp_path):
    saved = backup.save(folder, tmp_path)
    assert saved.parent == tmp_path and saved.name.startswith("podium-backup-20") and saved.suffix == ".zip"


def test_a_file_that_exists_is_never_overwritten(folder, tmp_path):
    (tmp_path / "thesis.zip").write_bytes(b"years of work")
    with pytest.raises(backup.BackupProblem, match="exists already"):
        backup.save(folder, tmp_path / "thesis.zip")
    assert (tmp_path / "thesis.zip").read_bytes() == b"years of work"


def test_a_folder_that_does_not_exist_is_named(folder, tmp_path):
    with pytest.raises(backup.BackupProblem, match="nowhere"):
        backup.save(folder, tmp_path / "nowhere" / "saved.zip")


def test_a_backup_that_breaks_off_leaves_nothing_behind(folder, tmp_path, monkeypatch):
    before = everything_in(folder)

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backup, "_add_files", full)
    with pytest.raises(OSError, match="No space"):
        backup.save(folder, tmp_path / "saved.zip")
    assert [path.name for path in tmp_path.iterdir()] == ["podium"]
    assert everything_in(folder) == before


def test_a_backup_leaves_the_files_beside_it_alone(folder, tmp_path):
    (tmp_path / "saved.zip.partial").write_bytes(b"of another program")
    backup.save(folder, tmp_path / "saved.zip")
    assert (tmp_path / "saved.zip.partial").read_bytes() == b"of another program"


def test_two_backups_to_the_same_name_do_not_write_into_each_other(folder, tmp_path, monkeypatch):
    add_files, saved = backup._add_files, tmp_path / "saved.zip"

    def second_one_in_between(package, data_dir):
        monkeypatch.setattr(backup, "_add_files", add_files)
        backup.save(folder, saved)
        return add_files(package, data_dir)

    monkeypatch.setattr(backup, "_add_files", second_one_in_between)
    assert backup.save(folder, saved) == saved
    backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread"]


def test_a_file_deleted_while_the_backup_runs_is_left_out(folder, tmp_path, monkeypatch):
    listed = backup._stored_files
    monkeypatch.setattr(backup, "_stored_files", lambda folder: [*listed(folder), f"files/ab/{'ab' * 32}"])
    saved = backup.save(folder, tmp_path / "saved.zip")
    with zipfile.ZipFile(saved) as package:
        assert json.loads(package.read("backup.json"))["files"] == 1


@pytest.mark.parametrize("empty_file", [False, True])
def test_without_any_data_there_is_nothing_to_back_up(tmp_path, empty_file):
    if empty_file:
        (paths.data_dir() / "podium.db").touch()
    with pytest.raises(backup.BackupProblem, match="nothing to back up"):
        backup.save(paths.data_dir(), tmp_path / "saved.zip")


def test_damaged_data_is_told_and_not_backed_up(folder, tmp_path):
    (folder / "podium.db").write_bytes(b"no database at all" * 1000)
    with pytest.raises(backup.BackupProblem, match="damaged"):
        backup.save(folder, tmp_path / "saved.zip")


# ---- restoring ----


def test_restoring_brings_back_the_moment_of_the_backup(folder, saved):
    add_chat(folder, "Later")
    later = store(folder, b"later")
    before = backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread"]
    assert (folder / "files" / store(folder, b"a picture")).read_bytes() == b"a picture"
    assert not (folder / "files" / later).exists()
    assert titles(before / "podium.db") == ["Bread", "Later"], "nothing is deleted"
    assert (before / "files" / later).read_bytes() == b"later"


def test_a_backup_can_be_restored_on_a_new_computer(folder, saved, tmp_path):
    new = tmp_path / "new"
    assert backup.restore(new, saved) is None
    assert titles(new / "podium.db") == ["Bread"]
    assert not (new / "app.key").exists() and not list(new.glob(".*"))


def test_the_key_here_stays_when_the_backup_has_none(folder, saved):
    key = (folder / "app.key").read_bytes()
    before = backup.restore(folder, saved)
    assert (folder / "app.key").read_bytes() == key and not (before / "app.key").exists()


def test_a_key_in_the_backup_replaces_the_one_here(folder, tmp_path):
    saved = backup.save(folder, tmp_path / "saved.zip", with_key=True)
    old = (folder / "app.key").read_bytes()
    (folder / "app.key").write_bytes(b"n" * 32)
    before = backup.restore(folder, saved)
    assert (folder / "app.key").read_bytes() == old
    assert (before / "app.key").read_bytes() == b"n" * 32


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permissions")
def test_only_its_owner_can_read_what_was_restored(folder, saved):
    backup.restore(folder, saved)
    restored = [folder / "podium.db", *(folder / "files").rglob("*")]
    assert all(path.stat().st_mode & 0o077 == 0 for path in restored)


def test_nothing_is_restored_while_podium_runs(folder, saved):
    before = everything_in(folder)
    with paths.folder_lock().acquire(blocking=False):
        with pytest.raises(backup.BackupProblem, match="Podium is running"):
            backup.restore(folder, saved)
        assert everything_in(folder) == before


def test_nothing_is_restored_while_another_program_has_the_chats_open(folder, saved):
    """`podium mcp` works on the same database, and holds no lock on the folder."""
    with closing(sqlite3.connect(folder / "podium.db")) as other:
        other.execute("PRAGMA journal_mode = WAL")
        other.execute("SELECT count(*) FROM conversations").fetchall()
        with pytest.raises(backup.BackupProblem, match="another program"):
            backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread"]


def test_a_damaged_database_can_be_replaced(folder, saved):
    (folder / "podium.db").write_bytes(b"no database at all" * 1000)
    backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread"]


def test_one_file_that_went_bad_here_does_not_make_the_backup_worthless(folder, tmp_path):
    picture = folder / "files" / store(folder, b"a picture")
    picture.write_bytes(b"a pict")
    backup.restore(folder, backup.save(folder, tmp_path / "saved.zip"))
    assert titles(folder / "podium.db") == ["Bread"] and picture.read_bytes() == b"a pict"


def test_what_is_no_backup_is_refused(folder, tmp_path):
    wrong = tmp_path / "wrong.zip"
    wrong.write_bytes(b"hello")
    exported = tmp_path / "export.zip"
    with zipfile.ZipFile(exported, "w") as package:
        package.writestr("podium.json", "{}")
    before = everything_in(folder)
    for source in (wrong, exported):
        with pytest.raises(backup.BackupProblem, match="not a Podium backup"):
            backup.restore(folder, source)
    with pytest.raises(backup.BackupProblem, match="There is no file"):
        backup.restore(folder, tmp_path / "missing.zip")
    assert everything_in(folder) == before


@pytest.mark.parametrize(
    "change",
    [
        lambda name, data: None if name.startswith("files/") else data,
        lambda name, data: None if name == "podium.db" else data,
        lambda name, data: data[: len(data) // 2] if name == "podium.db" else data,
    ],
    ids=["a file is missing", "no database", "half a database"],
)
def test_a_backup_that_is_not_complete_changes_nothing(folder, saved, tmp_path, change):
    repack(saved, tmp_path / "broken.zip", change)
    before = everything_in(folder)
    with pytest.raises(backup.BackupProblem, match="damaged or not complete"):
        backup.restore(folder, tmp_path / "broken.zip")
    assert everything_in(folder) == before


def test_a_backup_with_a_flipped_byte_changes_nothing(folder, saved):
    data = bytearray(saved.read_bytes())
    data[len(data) // 3] ^= 0xFF
    saved.write_bytes(data)
    before = everything_in(folder)
    with pytest.raises(backup.BackupProblem, match="damaged or not complete"):
        backup.restore(folder, saved)
    assert everything_in(folder) == before


@pytest.mark.parametrize("damage", ["a version nobody knows", "a name in no script", "contents packed with LZMA"])
def test_a_zip_python_cannot_read_is_refused_with_a_sentence(folder, saved, tmp_path, damage):
    broken = tmp_path / "broken.zip"
    with zipfile.ZipFile(saved) as old, zipfile.ZipFile(broken, "w", zipfile.ZIP_LZMA) as new:
        for name in old.namelist():
            new.writestr("\u00e9" if name == "podium.db" and "script" in damage else name, old.read(name))
    data = bytearray(broken.read_bytes())
    entry = data.index(b"PK\x01\x02")
    match damage:
        case "a version nobody knows":
            data[entry + 6] = 176
        case "a name in no script":
            data[data.index("\u00e9".encode(), entry)] = 0xFF
        case _:
            data[60:90] = bytes(30)
    broken.write_bytes(data)
    before = everything_in(folder)
    with pytest.raises(backup.BackupProblem, match="damaged"):
        backup.restore(folder, broken)
    assert everything_in(folder) == before


def test_a_backup_cannot_write_outside_of_the_folder(folder, saved, tmp_path):
    with zipfile.ZipFile(saved, "a") as package:
        package.writestr("files/../../evil", "x")
        package.writestr("../evil", "x")
    backup.restore(folder, saved)
    assert not list(tmp_path.rglob("evil"))


@pytest.mark.parametrize("newer", ["schema", "format"])
def test_a_backup_of_a_newer_podium_is_refused(folder, saved, tmp_path, monkeypatch, newer):
    if newer == "schema":
        monkeypatch.setattr(schema, "KNOWN", {"somethingelse"})
    else:
        monkeypatch.setattr(backup, "VERSION", 0)
    with pytest.raises(backup.BackupProblem, match="newer Podium"):
        backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread"]


def test_an_older_backup_is_brought_up_to_date(folder, saved, monkeypatch):
    def upgrade(connection):
        connection.exec_driver_sql("UPDATE conversations SET title = title || ' (upgraded)'")
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = 'next'")

    monkeypatch.setattr(schema, "KNOWN", schema.KNOWN | {"next"})
    monkeypatch.setattr(schema, "NEWEST", "next")
    monkeypatch.setattr(schema, "_upgrade", upgrade)
    backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread (upgraded)"]


def test_an_older_backup_that_cannot_be_upgraded_changes_nothing(folder, saved, monkeypatch):
    def upgrade(connection):
        raise RuntimeError("no such column")

    monkeypatch.setattr(schema, "NEWEST", "next")
    monkeypatch.setattr(schema, "_upgrade", upgrade)
    before = everything_in(folder)
    with pytest.raises(backup.BackupProblem, match="nothing was changed. The reason: no such column"):
        backup.restore(folder, saved)
    assert everything_in(folder) == before


def test_a_restore_that_breaks_off_puts_everything_back(folder, saved, monkeypatch):
    add_chat(folder, "Later")
    before = everything_in(folder)
    move = backup.os.replace

    def fails_at_the_new_database(source, target):
        if target == folder / "podium.db" and source.parent.name == "restoring":
            raise PermissionError(13, "Another program holds this file")
        move(source, target)

    monkeypatch.setattr(backup.os, "replace", fails_at_the_new_database)
    with pytest.raises(PermissionError):
        backup.restore(folder, saved)
    assert titles(folder / "podium.db") == ["Bread", "Later"]
    assert everything_in(folder).keys() == before.keys()


class Killed(BaseException):
    """What a process that is killed does not notice either: nothing of it is handled."""


@pytest.mark.parametrize("move", range(9))
def test_a_restore_that_is_killed_is_finished_or_never_happened(folder, tmp_path, monkeypatch, move):
    """At each of its moves. Without a database the next start would begin an empty Podium."""
    saved = backup.save(folder, tmp_path / "saved.zip", with_key=True)
    key = (folder / "app.key").read_bytes()
    add_chat(folder, "Later")
    (folder / "app.key").write_bytes(b"n" * 32)
    for ending in ("-wal", "-shm"):  # as beside a database that was damaged
        (folder / f"podium.db{ending}").touch()
    replace, moves = os.replace, []

    def killed_at_one_move(source, target):
        if len(moves) == move:
            raise Killed
        moves.append(target)
        replace(source, target)

    with monkeypatch.context() as patched, pytest.raises(Killed):
        patched.setattr(backup, "_let_go_of", lambda database: None)
        patched.setattr(backup.os, "replace", killed_at_one_move)
        backup.restore(folder, saved)

    assert backup.finish_restore(folder) == (move > 0)
    if move == 0:
        assert titles(folder / "podium.db") == ["Bread", "Later"] and (folder / "app.key").read_bytes() == b"n" * 32
        return
    assert titles(folder / "podium.db") == ["Bread"] and (folder / "app.key").read_bytes() == key
    assert (folder / "files" / store(folder, b"a picture")).read_bytes() == b"a picture"
    assert not (folder / "podium.db-wal").exists(), "it belongs to the other database"
    (old,) = folder.glob("backups/*/podium.db")
    assert titles(old) == ["Bread", "Later"], "nothing is deleted"
    assert not (folder / "restoring").exists() and not backup.finish_restore(folder)


def test_copies_that_killed_backups_and_restores_left_are_removed(folder):
    for name in (".restore-abc", ".backup-old", ".backup-at-work"):
        (folder / name).mkdir()
        (folder / name / "podium.db").write_bytes(b"every chat")
    os.utime(folder / ".backup-old", (0, 0))
    backup.finish_restore(folder)
    assert [path.name for path in folder.glob(".*")] == [".backup-at-work"]
