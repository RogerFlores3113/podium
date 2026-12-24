"""Skills over HTTP."""

import io
import json
import uuid
import zipfile

import pytest

from app.models import Skill
from app.services import skills

PDF = {"name": "pdf", "description": "Reads PDFs.", "body": "Open the file.", "files": {"notes.md": "Notes"}}
SKILL_MD = "---\nname: pdf\ndescription: Reads PDFs.\n---\nOpen the file."


@pytest.fixture
def add(client):
    async def add(**values) -> dict:
        answer = await client.post("/api/skills", json=PDF | values)
        assert answer.status_code == 200, answer.text
        return answer.json()

    return add


async def upload(client, name: str, data: bytes | str):
    return await client.post("/api/skills/import", files={"file": (name, data)})


async def names(client) -> list[str]:
    return [skill["name"] for skill in (await client.get("/api/skills")).json()]


async def test_every_route_needs_a_session(visitor):
    skill = f"/api/skills/{uuid.uuid4()}"
    for method, path in [
        ("GET", "/api/skills"),
        ("POST", "/api/skills"),
        ("POST", "/api/skills/import"),
        ("GET", skill),
        ("PATCH", skill),
        ("DELETE", skill),
    ]:
        assert (await visitor.request(method, path, json={})).status_code == 401, (method, path)


async def test_the_list_is_light_and_one_skill_has_everything(client, add):
    await add(name="word")
    made = await add()
    assert (made["description"], made["body"], made["files"]) == (
        "Reads PDFs.",
        "Open the file.",
        {"notes.md": "Notes"},
    )
    assert made["enabled"]
    listed = (await client.get("/api/skills")).json()
    assert [skill["name"] for skill in listed] == ["pdf", "word"]
    assert set(listed[0]) == {"id", "name", "description", "enabled", "created_at", "updated_at"}
    assert (await client.get(f"/api/skills/{made['id']}")).json() == made


async def test_signs_that_a_database_refuses_are_left_out(client, add):
    made = await add(description="a\0", files={"c.txt": "\0d"})
    assert (made["description"], made["files"]) == ("a", {"c.txt": "d"})
    changes, is_json = json.dumps({"body": "half an emoji \ud83d"}), {"Content-Type": "application/json"}
    changed = await client.patch(f"/api/skills/{made['id']}", content=changes, headers=is_json)
    assert changed.json()["body"] == "half an emoji \ufffd"


async def test_only_what_is_sent_is_changed(client, add):
    made = await add()
    path = f"/api/skills/{made['id']}"
    changed = (await client.patch(path, json={"enabled": False, "files": {"a/b.md": "b"}})).json()
    assert changed["enabled"] is False
    assert changed["files"] == {"a/b.md": "b"}, "the files are sent as a whole"
    assert changed["body"] == made["body"] and changed["updated_at"] > made["updated_at"]


async def test_what_does_not_fit_is_explained(client, add):
    made = await add()
    for answer, status, says in [
        (await client.post("/api/skills", json=PDF | {"name": "My PDF"}), 422, "small letters"),
        (await client.post("/api/skills", json=PDF), 409, "You already have a skill named pdf"),
        (await client.patch(f"/api/skills/{made['id']}", json={"description": ""}), 422, "needs a description"),
        (await client.patch(f"/api/skills/{made['id']}", json={"files": {"/a": ""}}), 422, "not a path inside"),
    ]:
        assert answer.status_code == status
        assert says in answer.json()["error"]["message"]


async def test_a_deleted_skill_is_gone(client, add):
    path = f"/api/skills/{(await add())['id']}"
    assert (await client.delete(path)).status_code == 204
    assert (await client.get(path)).status_code == 404
    assert await names(client) == []


async def test_a_skill_md_can_be_imported(client):
    answer = await upload(client, "SKILL.md", SKILL_MD)
    assert answer.status_code == 200
    (skill,) = answer.json()["skills"]
    assert (skill["name"], skill["description"], skill["enabled"]) == ("pdf", "Reads PDFs.", True)
    assert answer.json()["notes"] == []
    assert (await client.get(f"/api/skills/{skill['id']}")).json()["body"] == "Open the file."


async def test_an_archive_with_several_skills_can_be_imported(client, add):
    await add()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("all/pdf/SKILL.md", SKILL_MD)
        archive.writestr("all/pdf/fill.py", "print()")
        archive.writestr("all/word/SKILL.md", SKILL_MD.replace(": pdf", ": word"))
    answer = (await upload(client, "all.skill", data.getvalue())).json()
    assert [skill["name"] for skill in answer["skills"]] == ["pdf", "word"]
    assert any("never runs them" in note for note in answer["notes"])
    assert any("replaced" in note for note in answer["notes"])
    assert await names(client) == ["pdf", "word"]


async def test_an_upload_that_is_no_skill_is_refused(client, monkeypatch):
    answer = await upload(client, "cat.png", b"\x89PNG\0")
    assert (answer.status_code, answer.json()["error"]["kind"]) == (422, "invalid")
    monkeypatch.setattr(skills, "LARGEST_UPLOAD", 100)
    assert (await upload(client, "SKILL.md", SKILL_MD.ljust(100))).status_code == 200
    answer = await upload(client, "SKILL.md", SKILL_MD.ljust(101))
    assert (answer.status_code, answer.json()["error"]["kind"]) == (413, "too_large")


async def test_someone_elses_skill_looks_like_none(client, runtime, add):
    async with runtime.db.write() as session:
        theirs = Skill(user_id="someone-else", **PDF)
        session.add(theirs)
    path = f"/api/skills/{theirs.id}"
    assert await names(client) == []
    for answer in [
        await client.get(path),
        await client.patch(path, json={"enabled": False}),
        await client.delete(path),
    ]:
        assert answer.status_code == 404
        assert answer.json()["error"]["message"] == "This skill does not exist, or it was deleted."
    await add()
