"""Skills: instructions a model loads by itself when they fit.

The format is the one other apps use: a folder with a SKILL.md, which has a name and a description
at its top and the instructions below, and next to it more text files that the instructions mention.
"""

import asyncio
import io
import re
import stat
import struct
import uuid
import zipfile
import zlib
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath, PureWindowsPath

from sqlalchemy import bindparam, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.db import now
from app.errors import Problem, invalid, not_found
from app.models import Skill
from app.runs.parts import storable
from app.runtime import Runtime
from app.services.prompts import LONGEST_NAME, checked_name, flush

LARGEST_UPLOAD = 20_000_000  # bytes
LARGEST_FILE = 1_000_000  # bytes of one text file
MOST_TEXT = 20_000_000  # bytes of all of them together
MOST_FILES = 2_000
LONGEST_PATH = 500  # characters
LONGEST_DESCRIPTION = 1_024  # characters
SCRIPTS = {".py", ".sh", ".bash", ".js", ".mjs", ".ts", ".rb", ".pl", ".php", ".lua", ".ps1", ".bat", ".cmd"}

NO_SKILL = "There is no SKILL.md in this file. Choose a SKILL.md, or a zip file of the folder it is in."
ARCHIVE_STARTS = (b"PK\x03\x04", b"PK\x05\x06")
DAMAGED = "This archive is damaged, or not a plain zip file. Pack the folder again and add the new file."
LOCKED = "This archive is protected with a password. Pack the folder again without one."


@dataclass(frozen=True, slots=True)
class Folder:
    name: str
    description: str
    body: str
    files: dict[str, str]  # the other text files, by their path inside the folder


# ---- what a person has ----


async def listed(session: AsyncSession, user_id: str) -> list[Skill]:
    """By name, without the instructions and files, which can be large."""
    light = defer(Skill.body, raiseload=True), defer(Skill.files, raiseload=True)
    return list(
        await session.scalars(select(Skill).where(Skill.user_id == user_id).options(*light).order_by(Skill.name))
    )


ENABLED = select(Skill.name).where(Skill.user_id == bindparam("user"), Skill.enabled).order_by(Skill.name)


async def enabled_names(session: AsyncSession, user_id: str) -> list[str]:
    return list(await session.scalars(ENABLED, {"user": user_id}))


async def get_skill(session: AsyncSession, user_id: str, skill_id: uuid.UUID) -> Skill:
    skill = await session.get(Skill, skill_id)
    if skill is None or skill.user_id != user_id:
        raise not_found("skill")
    return skill


async def find(session: AsyncSession, user_id: str, name: str) -> Skill | None:
    """The one a model asks for. One that is switched off does not exist for it."""
    return await session.scalar(select(Skill).where(Skill.user_id == user_id, Skill.name == name, Skill.enabled))


async def add(session: AsyncSession, user_id: str, folder: Folder) -> Skill:
    skill = Skill(user_id=user_id, **_checked(asdict(folder)))
    session.add(skill)
    await flush(session, "skill", skill.name)
    return skill


async def change(session: AsyncSession, user_id: str, skill_id: uuid.UUID, changes: dict) -> Skill:
    """What is in `changes`: `name`, `description`, `body`, `files` (all of them), `enabled`."""
    skill = await get_skill(session, user_id, skill_id)
    for field, value in _checked(changes).items():
        setattr(skill, field, value)
    skill.updated_at = now()
    await flush(session, "skill", skill.name)
    return skill


async def import_upload(runtime: Runtime, user_id: str, name: str, data: bytes) -> tuple[list[Skill], list[str]]:
    """Keeps every skill in the file. Also says what the person should know about them, in sentences."""
    folders, notes = await asyncio.to_thread(read_upload, name, data)
    kept = []
    async with runtime.db.write() as session:
        for folder in folders:
            same = select(Skill).where(Skill.user_id == user_id, Skill.name == folder.name)
            old = await session.scalar(same)
            if old:
                kept.append(await change(session, user_id, old.id, asdict(folder)))
                notes.append(f"You had a skill named {old.name} already. It was replaced by the one in this file.")
            else:
                kept.append(await add(session, user_id, folder))
    return kept, notes


def _checked(values: dict) -> dict:
    """The same values, as far as they fit the format."""
    values = storable(values)
    checked = dict(values)
    if "name" in values:
        checked["name"] = checked_name(values["name"], "skill")
    if "description" in values:
        checked["description"] = _one_line(values["description"])  # as it stands in the list a model gets
        if not checked["description"]:
            raise invalid("A skill needs a description, so that a model knows when to use it.")
        if len(checked["description"]) > LONGEST_DESCRIPTION:
            raise invalid(f"The description of a skill has at most {LONGEST_DESCRIPTION:,} characters.")
    if "body" in values and not values["body"].strip():
        raise invalid("A skill needs instructions.")
    if "files" in values:
        for path in values["files"]:
            if _inside(path) != path:
                raise invalid(f"{path or 'An empty name'} is not a path inside the folder of the skill.")
        if sum(map(len, values["files"].values())) > MOST_TEXT:
            raise invalid(f"The files of a skill have at most {MOST_TEXT // 1_000_000} MB together.")
    return checked


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _inside(path: str) -> str | None:
    """The path with plain slashes, or None when it leads out of the folder."""
    known = PureWindowsPath(path)  # also understands the other kind of slash, and drives
    return None if known.drive or known.root or ".." in known.parts else known.as_posix()


# ---- reading an upload ----


def read_upload(name: str, data: bytes) -> tuple[list[Folder], list[str]]:
    """The skills in a SKILL.md or in an archive of folders, and what the person should know about them."""
    files = _unpacked(data) if data.startswith(ARCHIVE_STARTS) else {PurePosixPath("SKILL.md"): _text(data)}
    folders: dict[str, Folder] = {}
    notes, reasons = [], []
    for home, inside in _homes(files).items():
        where = str(home / "SKILL.md")
        try:
            folder, more = _folder(where, inside, home.name or PurePosixPath(name).stem)
            if folder.name in folders:
                raise invalid(f"{where} is a second skill named {folder.name}.")
        except Problem as problem:
            reasons.append(problem.message)
            continue
        folders[folder.name] = folder
        notes += more
    if not folders:
        raise invalid(reasons[0] if reasons else NO_SKILL)
    return list(folders.values()), [*(f"{reason} It was left out." for reason in reasons), *notes]


def _folder(where: str, inside: dict[str, str | None], other_name: str) -> tuple[Folder, list[str]]:
    """One skill. None stands for a file that is not text."""
    main = next(path for path in inside if path.lower() == "skill.md")
    text = inside[main]
    if text is None:
        raise invalid(f"{where} is not text, or larger than {LARGEST_FILE // 1_000_000} MB.")
    fields, body = front_matter(text)
    name = _as_name(fields.get("name", "")) or _as_name(other_name)
    description, notes = fields.get("description", ""), []
    if not name:
        raise invalid(f"{where} has no name. Write one at its top, like name: weekly-report.")
    if not description:
        raise invalid(f"{where} has no description. Write one at its top, so that a model knows when to use the skill.")
    if not body:
        raise invalid(f"{where} has no instructions.")
    if len(description) > LONGEST_DESCRIPTION:
        description = description[: LONGEST_DESCRIPTION - 1].rsplit(" ", 1)[0] + "…"
        limit = f"{LONGEST_DESCRIPTION:,} characters"
        notes.append(f"The description of {name} is longer than {limit}, so its end was cut off.")
    others = {path: text for path, text in inside.items() if path != main}
    files = {path: text for path, text in others.items() if text is not None}
    if len(files) < len(others):
        notes.append(_left_out(name, [path for path, text in others.items() if text is None]))
    if any(PurePosixPath(path).suffix.lower() in SCRIPTS or text.startswith("#!") for path, text in files.items()):
        notes.append(f"{name} has scripts. A model can read them, but Podium never runs them.")
    return Folder(name, description, body, files), notes


def _left_out(name: str, paths: list[str]) -> str:
    many = "1 file was" if len(paths) == 1 else f"{len(paths)} files were"
    more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
    limit = f"{LARGEST_FILE // 1_000_000} MB"
    return f"{name}: {many} left out, because a skill holds only text of up to {limit} a file: " + (
        ", ".join(paths[:5]) + more + "."
    )


def _as_name(text: str) -> str:
    """Makes weekly-report of Weekly Report."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:LONGEST_NAME].rstrip("-")


def _homes(files: dict[PurePosixPath, str | None]) -> dict[PurePosixPath, dict[str, str | None]]:
    """The folders with a SKILL.md and what is in each. Every file belongs to the nearest one above it."""
    homes = {path.parent: {} for path in sorted(files) if path.name.lower() == "skill.md"}
    for path, text in files.items():
        home = next((folder for folder in path.parents if folder in homes), None)
        if home is not None:
            homes[home][path.relative_to(home).as_posix()] = text
    return homes


# ---- archives ----


def _unpacked(data: bytes) -> dict[PurePosixPath, str | None]:
    """The files of an archive by path. None stands for one that is not text, or too large."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MOST_FILES:
                raise invalid(f"This archive has more than {MOST_FILES:,} files.")
            return _texts(archive, [entry for entry in entries if _is_of_interest(entry)])
    except (zipfile.BadZipFile, zlib.error, struct.error, EOFError, OSError, ValueError) as error:
        raise invalid(DAMAGED) from error


def _is_of_interest(entry: zipfile.ZipInfo) -> bool:
    """Not folders, links, and what macOS adds to every archive."""
    path = PurePosixPath(entry.filename)
    is_link = stat.S_ISLNK(entry.external_attr >> 16)
    return not (entry.is_dir() or is_link or path.parts[:1] == ("__MACOSX",) or path.name == ".DS_Store")


def _texts(archive: zipfile.ZipFile, entries: list[zipfile.ZipInfo]) -> dict[PurePosixPath, str | None]:
    texts, size = {}, 0
    for entry in entries:
        path = _inside(entry.filename)
        if path is None:
            raise invalid(f"This archive holds a file that belongs outside of its folder: {entry.filename}")
        if len(path) > LONGEST_PATH:
            raise invalid(f"This archive holds a file whose path is longer than {LONGEST_PATH} characters.")
        if entry.flag_bits & 1:
            raise invalid(LOCKED)
        if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise invalid(DAMAGED)  # the other methods cannot be read in small steps
        text = _text(_contents(archive, entry)) if entry.file_size <= LARGEST_FILE else None
        size += entry.file_size if text else 0
        if size > MOST_TEXT:
            raise invalid(f"The text files in this archive have more than {MOST_TEXT // 1_000_000} MB together.")
        texts[PurePosixPath(path)] = text
    return texts


def _contents(archive: zipfile.ZipFile, entry: zipfile.ZipInfo) -> bytes:
    """An archive can say that a file is small when it is not. Asking for a number of bytes unpacks no more."""
    with archive.open(entry) as file:
        return file.read(LARGEST_FILE + 1)


def _text(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


# ---- the top of a SKILL.md ----

_FIELD = re.compile(r"([A-Za-z][\w-]*)[ \t]*:(?:[ \t]+(.*))?")
_BLOCK = re.compile(r"[|>][-+0-9]*(?: |$)")
_DOUBLE = re.compile(r'"((?:[^"\\]|\\.)*)"(?:\s+#.*)?', re.DOTALL)
_SINGLE = re.compile(r"'((?:[^']|'')*)'(?: #.*)?")
_ESCAPE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U(000[0-9a-fA-F]{5}|0010[0-9a-fA-F]{4})|\n[ \t]*|(.))")


def front_matter(text: str) -> tuple[dict[str, str], str]:
    """The fields at the top of a SKILL.md, each as one line of text, and what comes below.

    The top is YAML. This reads as much of it as names and descriptions need: plain, quoted and
    folded text. Of anything else, like a list, it makes some text that nobody asks for.
    """
    lines = re.split(r"\r\n|\r|\n", text.removeprefix("\ufeff"))
    end = next((number for number, line in enumerate(lines) if number and line.rstrip() in ("---", "...")), None)
    if lines[0].rstrip() != "---" or end is None:
        return {}, text
    fields: dict[str, list[str]] = {}
    current: list[str] = []
    for line in lines[1:end]:
        if field := _FIELD.fullmatch(line):
            current = fields[field[1].lower()] = [field[2] or ""]
        elif not line.startswith("#"):
            current.append(line)
    return {name: _value("\n".join(written)) for name, written in fields.items()}, "\n".join(lines[end + 1 :]).strip()


def _value(written: str) -> str:
    if quoted := _DOUBLE.fullmatch(written.strip()):
        return _one_line(_ESCAPE.sub(_character, quoted[1]))
    written = _one_line(written)
    if block := _BLOCK.match(written):
        return written[block.end() :]
    if quoted := _SINGLE.fullmatch(written):
        return quoted[1].replace("''", "'").strip()
    return re.split(r"(?:^| )#", written, maxsplit=1)[0]


def _character(escape: re.Match) -> str:
    code = int(escape[1] or escape[2] or escape[3] or "0", 16)
    if code:
        return "" if 0xD800 <= code < 0xE000 else chr(code)  # half a character, which cannot be stored
    return {"n": " ", "t": " ", "r": " "}.get(escape[4], escape[4] or "")
