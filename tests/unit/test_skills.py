"""Skills: the SKILL.md format, uploads with one or many of them, and what is kept."""

import io
import stat
import struct
import time
import tracemalloc
import zipfile

import pytest

from app.errors import Problem
from app.models import Skill
from app.services import skills

PDF = "---\nname: pdf\ndescription: Reads PDFs.\n---\nOpen the file.\n"


def packed(files: dict[str, str | bytes], **changes) -> bytes:
    """A zip file. `changes` are set on every entry."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            entry = zipfile.ZipInfo(name)
            entry.compress_type = zipfile.ZIP_DEFLATED
            for attribute, value in changes.items():
                setattr(entry, attribute, value)
            archive.writestr(entry, content)
    return data.getvalue()


def refusal(name: str, data: bytes) -> str:
    with pytest.raises(Problem) as problem:
        skills.read_upload(name, data)
    assert problem.value.status == 422
    return problem.value.message


# ---- the top of a SKILL.md ----


@pytest.mark.parametrize(
    ("written", "description"),
    [
        ("description: Reads PDFs: all of them", "Reads PDFs: all of them"),
        ("description:   Reads C# files   # and more", "Reads C# files"),
        ("description: 'It''s for \"PDFs\"'", 'It\'s for "PDFs"'),
        ('description: "Say \\"PDF\\": \\u00fc\\xe9 \\U0001F600 a\\\\b\\tc" # really', 'Say "PDF": üé 😀 a\\b c'),
        ('description: "Quick" fixes for "code"', '"Quick" fixes for "code"'),
        ("description: Reads PDFs\n  and fills\n  their forms", "Reads PDFs and fills their forms"),
        ('description: "Reads PDFs\\\n  \\ and fi\\\n  lls\n\n  their forms"', "Reads PDFs and fills their forms"),
        (
            "description: >\n  Reads PDFs\n  and fills forms.\n\n  Use it: always.",
            "Reads PDFs and fills forms. Use it: always.",
        ),
        ("description: |-\n  Reads PDFs\n  # not a comment", "Reads PDFs # not a comment"),
        ("description:\n  Reads PDFs", "Reads PDFs"),
        ("description:", ""),
        ('description: ""', ""),
        ("Description: Reads PDFs", "Reads PDFs"),
        ("# a comment\ndescription: Reads PDFs\n# another one", "Reads PDFs"),
        ("metadata:\n  description: of something else\ndescription: Reads PDFs", "Reads PDFs"),
        ("description: Reads PDFs\nallowed-tools:\n- Read\n- Write\nmetadata:\n  description: x", "Reads PDFs"),
        ('description: "\\ud800\\x00ok"', "ok"),
    ],
)
def test_descriptions_are_read_however_they_are_written(written, description):
    fields, body = skills.front_matter(f"---\nname: pdf\n{written}\nlicense: MIT\n---\n\nOpen the file.\n")
    assert (fields["description"], fields["name"], fields["license"]) == (description, "pdf", "MIT")
    assert body == "Open the file."


def test_files_from_windows_and_a_line_in_the_text_do_not_confuse():
    fields, body = skills.front_matter("\ufeff---\r\nname: pdf\r\n---\r\nOne\r\n\r\n---\r\n\r\nTwo")
    assert fields == {"name": "pdf"}
    assert body == "One\n\n---\n\nTwo"


@pytest.mark.parametrize("text", ["", "Just text", "---\nname: pdf\nnever closed", "Text\n---\nname: pdf\n---"])
def test_text_without_a_top_is_all_text(text):
    assert skills.front_matter(text) == ({}, text)


# ---- uploads ----


def test_a_single_skill_md():
    (skill,), notes = skills.read_upload("SKILL.md", PDF.encode())
    assert skill == skills.Folder("pdf", "Reads PDFs.", "Open the file.", {})
    assert notes == []


def test_a_folder_in_an_archive_with_everything_that_is_text():
    files = {"pdf/": "", "pdf/SKILL.md": PDF, "pdf/reference.md": "\ufeffGrüße", "pdf/forms/fields.json": "{}"}
    (skill,), notes = skills.read_upload("pdf.skill", packed(files))
    assert skill.name == "pdf" and notes == []
    assert skill.files == {"reference.md": "Grüße", "forms/fields.json": "{}"}


def test_several_skills_and_what_does_not_belong_to_any():
    two = PDF.replace("name: pdf", "name: word")
    files = {
        "repo/README.md": "about all of them",
        "repo/.claude/skills/pdf/SKILL.md": PDF,
        "repo/.claude/skills/pdf/notes.md": "for pdf",
        "repo/.claude/skills/pdf/word/skill.md": two,
        "repo/.claude/skills/pdf/word/notes.md": "for word",
    }
    found, notes = skills.read_upload("repo-main.zip", packed(files))
    assert {skill.name: skill.files for skill in found} == {
        "pdf": {"notes.md": "for pdf"},
        "word": {"notes.md": "for word"},
    }
    assert notes == []


@pytest.mark.parametrize(
    ("upload", "path", "top", "name"),
    [
        ("a.zip", "x/SKILL.md", "name: My Skill (v2)\n", "my-skill-v2"),
        ("a.zip", "x/SKILL.md", "name: '日本語'\n", "x"),
        ("a.zip", "Weekly Report/SKILL.md", "", "weekly-report"),
        ("weekly-report.skill", "SKILL.md", "", "weekly-report"),
        ("a.zip", "x/SKILL.md", f"name: {'long ' * 20}\n", ("long-" * 13)[:64].rstrip("-")),
    ],
)
def test_a_name_is_made_to_fit_or_taken_from_the_folder(upload, path, top, name):
    (skill,), _ = skills.read_upload(upload, packed({path: f"---\n{top}description: Something.\n---\nText"}))
    assert skill.name == name


def test_what_is_not_text_is_left_out_and_named():
    many = {f"pdf/fonts/{number}.ttf": b"\0\1" for number in range(7)}
    files = {"pdf/SKILL.md": PDF, "pdf/logo.png": b"\x89PNG\xff", "pdf/huge.csv": "1," * 600_000, "pdf/a.md": "a"}
    (skill,), notes = skills.read_upload("pdf.zip", packed(files | many))
    assert skill.files == {"a.md": "a"}
    (note,) = notes
    assert note.startswith("pdf: 9 files were left out")
    assert "logo.png, huge.csv" in note and "and 4 more" in note


def test_scripts_are_kept_as_text_and_the_person_is_told_that_nothing_runs_them():
    files = {"pdf/SKILL.md": PDF, "pdf/scripts/fill.py": "print()", "pdf/run": "#!/bin/sh\nls"}
    (skill,), notes = skills.read_upload("pdf.zip", packed(files))
    assert skill.files.keys() == {"scripts/fill.py", "run"}
    assert notes == ["pdf has scripts. A model can read them, but Podium never runs them."]


def test_a_description_that_is_too_long_is_cut():
    (skill,), notes = skills.read_upload("a.md", PDF.replace("Reads PDFs.", "word " * 400).encode())
    assert 1_000 < len(skill.description) <= 1_024 and skill.description.endswith("word…")
    assert notes == ["The description of pdf is longer than 1,024 characters, so its end was cut off."]


def test_one_broken_skill_does_not_keep_the_others_out():
    files = {"a/SKILL.md": "No top at all", "b/SKILL.md": PDF, "c/SKILL.md": PDF, "d/SKILL.md": b"\xff\0"}
    (skill,), notes = skills.read_upload("all.zip", packed(files))
    assert skill.name == "pdf"
    assert [note.split()[0] for note in notes] == ["a/SKILL.md", "c/SKILL.md", "d/SKILL.md"]
    assert "description" in notes[0] and "second skill named pdf" in notes[1] and "not text" in notes[2]


def test_files_of_the_operating_system_and_links_are_ignored():
    link = zipfile.ZipInfo("pdf/link.md")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    data = io.BytesIO(packed({"pdf/SKILL.md": PDF, "__MACOSX/pdf/._SKILL.md": b"\0", "pdf/.DS_Store": b"\0"}))
    with zipfile.ZipFile(data, "a") as archive:
        archive.writestr(link, "/etc/passwd")
    (skill,), notes = skills.read_upload("pdf.zip", data.getvalue())
    assert skill.files == {} and notes == []


# ---- uploads that are refused ----


@pytest.mark.parametrize(
    ("upload", "says"),
    [
        (b"", "has no description"),
        (b"Just some text", "has no description"),
        (b"---\nname: pdf\n---\nOpen the file.", "has no description"),
        (b"---\nname: pdf\ndescription: Reads PDFs.\n---\n \n", "has no instructions"),
        (b"\x89PNG\r\n\0", "SKILL.md is not text"),
        (packed({}), "no SKILL.md"),
        (packed({"README.md": "x"}), "no SKILL.md"),
        (packed({"a/SKILL.md": "x", "b/SKILL.md": "x"}), "has no description"),
        (packed({"SKILL.md": PDF, "../../etc/passwd": "x"}), "outside"),
        (packed({"SKILL.md": PDF, "/etc/passwd": "x"}), "outside"),
        (packed({"SKILL.md": PDF, "C:\\Windows\\x.txt": "x"}), "outside"),
        (packed({"SKILL.md": PDF, "a\\..\\..\\x.txt": "x"}), "outside"),
        (packed({f"{number}.md": "" for number in range(2_001)}), "2,000 files"),
        (packed({"SKILL.md": PDF} | {f"{number}.md": "x" * 999_000 for number in range(21)}), "20 MB"),
        (packed({"SKILL.md": PDF})[:-30], "damaged"),
        (b"PK\x03\x04 and nothing else", "damaged"),
    ],
)
def test_what_cannot_be_imported_is_refused_with_a_reason(upload, says):
    assert says in refusal("upload", upload)


def test_folders_inside_each_other_without_end_are_refused_quickly():
    deep = {"SKILL.md": PDF} | {f"{'a/' * 20_000}{number}.md": "x" for number in range(3)}
    started = time.process_time()
    assert "longer than" in refusal("a.zip", packed(deep))
    assert time.process_time() - started < 1


def test_an_archive_with_a_password_is_refused():
    data = bytearray(packed({"SKILL.md": PDF}))
    for start, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        data[data.index(start) + offset] |= 1
    assert "password" in refusal("a.zip", bytes(data))


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_packing_that_cannot_be_read_in_small_steps_is_refused(method):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", method) as archive:
        archive.writestr("SKILL.md", PDF)
    assert "plain zip file" in refusal("a.zip", data.getvalue())


def test_a_file_that_lies_about_its_size_does_not_fill_the_memory():
    bomb = packed({"SKILL.md": PDF, "a.txt": b"0" * 200_000_000})
    entry = bomb.index(b"a.txt", bomb.index(b"PK\x01\x02")) - 46
    lying = bomb[: entry + 24] + struct.pack("<L", 1_000) + bomb[entry + 28 :]
    tracemalloc.start()
    try:
        assert "damaged" in refusal("a.zip", lying)
        assert tracemalloc.get_traced_memory()[1] < 20_000_000
    finally:
        tracemalloc.stop()


# ---- keeping them ----


async def test_a_skill_is_kept_with_its_files(runtime):
    async with runtime.db.write() as session:
        made = await skills.add(session, "local", skills.Folder("pdf", " Reads\nPDFs. ", "Open it.", {"a/b.md": "x"}))
    async with runtime.db.read() as session:
        kept = await skills.get_skill(session, "local", made.id)
    assert (kept.name, kept.description, kept.body, kept.files) == ("pdf", "Reads PDFs.", "Open it.", {"a/b.md": "x"})
    assert kept.enabled


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"name": "My Skill"}, "small letters"),
        ({"description": " "}, "needs a description"),
        ({"description": "x" * 1_025}, "1,024 characters"),
        ({"body": "\n"}, "needs instructions"),
        ({"files": {"../a.md": "x"}}, "not a path inside"),
        ({"files": {"": "x"}}, "not a path inside"),
        ({"files": {"a.md": "x" * 20_000_001}}, "20 MB"),
    ],
)
async def test_what_does_not_fit_the_format_is_refused(runtime, changes, says):
    good = {"name": "pdf", "description": "Reads PDFs.", "body": "Open it.", "files": {}}
    async with runtime.db.write() as session:
        with pytest.raises(Problem, match=says):
            await skills.add(session, "local", skills.Folder(**good | changes))
        made = await skills.add(session, "local", skills.Folder(**good))
        with pytest.raises(Problem, match=says):
            await skills.change(session, "local", made.id, changes)


async def test_importing_a_skill_again_updates_it(runtime):
    async with runtime.db.write() as session:
        old = await skills.add(session, "local", skills.Folder("pdf", "Old", "Old", {"old.md": "x"}))
        await skills.change(session, "local", old.id, {"enabled": False})
        session.add(Skill(user_id="someone-else", name="pdf", description="Theirs", body="x"))
    files = {"pdf/SKILL.md": PDF, "pdf/new.md": "y", "word/SKILL.md": PDF.replace(": pdf", ": word")}
    imported, notes = await skills.import_upload(runtime, "local", "all.zip", packed(files))
    assert [(skill.name, skill.id == old.id) for skill in imported] == [("pdf", True), ("word", False)]
    assert notes == ["You had a skill named pdf already. It was replaced by the one in this file."]
    async with runtime.db.read() as session:
        pdf = await skills.get_skill(session, "local", old.id)
        assert (pdf.description, pdf.body, pdf.files) == ("Reads PDFs.", "Open the file.", {"new.md": "y"})
        assert not pdf.enabled, "what the person switched off stays off"
        assert pdf.updated_at > pdf.created_at
        assert [skill.name for skill in await skills.listed(session, "local")] == ["pdf", "word"]


async def test_only_what_is_switched_on_is_found_by_name(runtime):
    async with runtime.db.write() as session:
        for name in ("word", "pdf", "off"):
            await skills.add(session, "local", skills.Folder(name, "x", "x", {}))
        off = await skills.find(session, "local", "off")
        await skills.change(session, "local", off.id, {"enabled": False})
    async with runtime.db.read() as session:
        assert await skills.enabled_names(session, "local") == ["pdf", "word"]
        assert (await skills.find(session, "local", "pdf")).name == "pdf"
        assert await skills.find(session, "local", "off") is None
        assert await skills.find(session, "someone-else", "pdf") is None
        assert await skills.enabled_names(session, "someone-else") == []
