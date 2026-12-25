"""The routes for files: uploads with limits, and contents that cannot do anything in a browser."""

import asyncio
import tracemalloc
import uuid

import pytest
from sqlalchemy import select

from app import appkey
from app.config import settings
from app.db import new_id
from app.models import Chunk, Conversation, File, Message, Project
from app.services import extract, files

PNG = b"\x89PNG\r\n\x1a\n" + bytes(20)
FIELDS = {
    *("id", "name", "mime", "kind", "size", "status", "error", "page_count", "tokens"),
    *("chat_id", "project_id", "created_at"),
}


async def add(client, name="notes.txt", data=b"Hello there.", **place) -> dict:
    answer = await client.post("/api/files", files={"file": (name, data)}, data=place)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def save(runtime, row):
    async with runtime.db.write() as session:
        session.add(row)
    return row


@pytest.fixture
async def key(client) -> str:
    return (await client.get("/api/me")).json()["files_key"]


@pytest.fixture
async def of_another(runtime) -> File:
    path = await runtime.storage.put("other", b"secret")
    return await save(runtime, File(user_id="other", name="secret.txt", storage_path=path, status="ready", text="s"))


# ---- adding ----


async def test_a_small_text_comes_back_ready(client):
    file = await add(client)
    assert set(file) == FIELDS
    assert (file["name"], file["kind"], file["mime"], file["size"]) == ("notes.txt", "text", "text/plain", 12)
    assert (file["status"], file["error"], file["tokens"]) == ("ready", None, 3)
    assert (file["chat_id"], file["project_id"]) == (None, None)


async def test_quotes_in_the_name_of_a_file_are_shown_as_quotes(client):
    boundary = 'Content-Disposition: form-data; name="file"; filename="a %22quoted%22.txt"'  # as a browser writes it
    form = f"--line\r\n{boundary}\r\nContent-Type: text/plain\r\n\r\nHello\r\n--line--\r\n"
    headers = {"Content-Type": "multipart/form-data; boundary=line"}
    answer = await client.post("/api/files", content=form, headers=headers)
    assert answer.json()["name"] == 'a "quoted".txt'
    assert (await add(client, "100%.txt"))["name"] == "100%.txt"


async def test_a_file_that_takes_long_comes_back_while_it_is_read(client, monkeypatch):
    hold = asyncio.Event()

    async def slow(_data, _name):
        await hold.wait()

    monkeypatch.setattr(extract, "extract", slow)
    monkeypatch.setattr("app.api.files.PATIENCE", 0.01)
    file = await add(client)
    assert (file["status"], file["tokens"]) == ("processing", None)


async def test_an_upload_does_not_stay_in_memory_while_its_file_is_read(client, monkeypatch):
    used = []

    async def measure(*_):
        used.append(tracemalloc.get_traced_memory()[0])

    monkeypatch.setattr(files, "_start", lambda *_: None)
    monkeypatch.setattr(files, "wait_until_read", measure)
    form = {"file": ("a.bin", bytes(8_000_000))}
    tracemalloc.start()
    try:
        await client.post("/api/files", files=form)
    finally:
        tracemalloc.stop()
    assert used[0] < 8_000_000


async def test_a_broken_file_is_added_with_a_sentence_about_it(client):
    file = await add(client, "report.pdf", b"This is no PDF.")
    assert file["status"] == "error"
    assert "not one" in file["error"]


async def test_a_file_opens_a_chat_that_does_not_exist_yet(client, runtime):
    chat_id = str(new_id())
    assert (await add(client, chat_id=chat_id))["chat_id"] == chat_id
    async with runtime.db.read() as session:
        assert (await session.get(Conversation, uuid.UUID(chat_id))).user_id == "local"


async def test_a_file_goes_into_a_project(client, runtime):
    project = await save(runtime, Project(user_id="local", name="P"))
    file = await add(client, project_id=str(project.id))
    assert file["project_id"] == str(project.id)
    listed = (await client.get("/api/files", params={"project_id": str(project.id)})).json()
    assert [one["id"] for one in listed] == [file["id"]]
    assert (await client.get("/api/files")).json() == []


async def test_a_file_too_large_is_refused_and_nothing_stays(client, runtime, monkeypatch):
    monkeypatch.setattr(files, "MOST_LOCAL", 1_000_000)
    for size in (1_000_001, 3_000_000):
        answer = await client.post("/api/files", files={"file": ("a.txt", b"x" * size)})
        assert answer.status_code == 413
        assert "larger than 1 MB" in answer.json()["error"]["message"]
    assert (await add(client, data=b"x" * 1_000_000))["size"] == 1_000_000
    async with runtime.db.read() as session:
        assert len(list(await session.scalars(select(File.id)))) == 1


async def test_a_form_that_makes_no_sense_is_refused(client):
    both = {"chat_id": str(new_id()), "project_id": str(new_id())}
    file = {"file": ("a.txt", b"x")}
    wrong = [
        {"files": file, "data": both},
        {"files": file, "data": {"chat_id": "7"}},
        {"files": {"other": ("a.txt", b"x")}},
        {"files": {"file": (None, "only words")}},
        {"files": {"file": ("a.txt", b"")}},
        {"json": {"file": "x"}},
        {},
        {"content": b"--x", "headers": {"Content-Type": "multipart/form-data; boundary=y"}},
    ]
    for form in wrong:
        answer = await client.post("/api/files", **form)
        assert (answer.status_code, answer.json()["error"]["kind"]) == (422, "invalid"), form


# ---- looking and changing ----


async def test_the_library_lists_its_files_newest_first(client):
    for name in ("a.txt", "b.txt"):
        await add(client, name)
    await add(client, "in-a-chat.txt", chat_id=str(new_id()))
    assert [file["name"] for file in (await client.get("/api/files")).json()] == ["b.txt", "a.txt"]


async def test_one_file_can_be_looked_at_renamed_and_moved(client, runtime):
    project = await save(runtime, Project(user_id="local", name="P"))
    file = await add(client)
    address = f"/api/files/{file['id']}"
    assert (await client.get(address)).json() == file
    changed = (await client.patch(address, json={"name": "b.txt", "project_id": str(project.id)})).json()
    assert (changed["name"], changed["project_id"]) == ("b.txt", str(project.id))
    assert (await client.patch(address, json={"name": "c.txt"})).json()["project_id"] == str(project.id)
    assert (await client.patch(address, json={"project_id": None})).json()["project_id"] is None
    assert (await client.patch(address, json={"name": " "})).status_code == 422


async def test_a_deleted_file_is_gone(client, key):
    file = await add(client)
    address = f"/api/files/{file['id']}"
    assert (await client.delete(address)).status_code == 204
    for path in ("", "/text", f"/content?key={key}"):
        assert (await client.get(address + path)).status_code == 404
    assert (await client.delete(address)).status_code == 404


async def test_a_file_taken_out_of_a_message_goes_unless_a_message_shows_it(client, runtime):
    chat = Conversation(user_id="local")
    await save(runtime, chat)
    sent, unsent = [await add(client, f"{name}.txt", chat_id=str(chat.id)) for name in ("sent", "unsent")]
    kept = await add(client, "library.txt")
    parts = [{"type": "file", "file_id": sent["id"]}]
    await save(runtime, Message(conversation_id=chat.id, user_id="local", role="user", parts=parts, content=""))
    for file in (sent, unsent, kept):
        assert (await client.delete(f"/api/files/{file['id']}?unsent=true")).status_code == 204
    left = {
        name: (await client.get(f"/api/files/{file['id']}")).status_code
        for name, file in {"sent": sent, "unsent": unsent, "kept": kept}.items()
    }
    assert left == {"sent": 200, "unsent": 404, "kept": 200}


async def test_the_text_comes_with_its_pages(client, runtime):
    file = await add(client)
    assert (await client.get(f"/api/files/{file['id']}/text")).json() == {"text": "Hello there.", "pages": None}
    about = {"storage_path": "x", "status": "ready", "text": "One.\fTwo.", "page_count": 2}
    pdf = await save(runtime, File(user_id="local", name="a.pdf", **about))
    assert (await client.get(f"/api/files/{pdf.id}/text")).json()["pages"] == ["One.", "Two."]
    picture = await add(client, "a.png", PNG)
    assert (await client.get(f"/api/files/{picture['id']}/text")).json() == {"text": "", "pages": None}


# ---- contents ----


async def content(client, key, name, data, **headers):
    file = await add(client, name, data)
    return await client.get(f"/api/files/{file['id']}/content", params={"key": key}, headers=headers)


async def test_a_picture_is_shown_and_kept_by_the_browser(client, key):
    answer = await content(client, key, "cat.png", PNG)
    assert (answer.status_code, answer.content, answer.headers["content-type"]) == (200, PNG, "image/png")
    assert answer.headers["content-disposition"].startswith("inline")
    assert answer.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert answer.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("name", ["page.html", "drawing.svg", "data.xml", "code.js"])
async def test_what_could_run_is_only_downloaded(client, key, name):
    answer = await content(client, key, name, b"<html><script>alert(1)</script></html>")
    assert answer.headers["content-disposition"].startswith("attachment")
    assert "default-src 'none'" in answer.headers["content-security-policy"]
    assert "sandbox" in answer.headers["content-security-policy"]


async def test_a_name_cannot_add_a_header(client, key):
    answer = await content(client, key, 'Über "x"\r\nSet-Cookie: a.zip', b"\0\1\2")
    assert "set-cookie" not in answer.headers
    assert answer.headers["content-disposition"].startswith("attachment; filename*=utf-8''")


async def test_a_part_of_a_file_can_be_asked_for(client, key):
    answer = await content(client, key, "a.txt", b"0123456789", Range="bytes=2-4")
    assert (answer.status_code, answer.content) == (206, b"234")
    assert answer.headers["content-range"] == "bytes 2-4/10"
    assert (await content(client, key, "a.txt", b"0123456789", Range="bytes=20-")).status_code == 416


async def test_contents_from_another_storage_come_the_same_way(client, runtime, key, monkeypatch, tmp_path):
    class Elsewhere:
        contents = {}

        async def put(self, _user_id, data):
            self.contents["x"] = data
            return "x"

        async def get(self, path):
            return self.contents[path]

        async def holds(self, path):
            return path in self.contents

    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "copies"))
    (tmp_path / "copies").mkdir()
    monkeypatch.setattr(runtime, "storage", Elsewhere())
    answer = await content(client, key, "a.txt", b"0123456789", Range="bytes=2-4")
    assert (answer.status_code, answer.content) == (206, b"234")
    for impossible, status in (("bytes=99-", 416), ("lines=1-2", 400)):
        assert (await content(client, key, "a.txt", b"0123456789", Range=impossible)).status_code == status
    assert list((tmp_path / "copies").iterdir()) == []


async def test_contents_that_are_missing_say_so(client, runtime, key):
    file = await save(runtime, File(user_id="local", name="a.txt", storage_path="aa/gone", status="ready"))
    answer = await client.get(f"/api/files/{file.id}/content", params={"key": key})
    assert (answer.status_code, answer.json()["error"]["message"]) == (404, files.GONE)


async def test_only_a_hosted_podium_shows_pictures_to_its_interface_on_another_host(client, key, monkeypatch):
    file = await add(client, "cat.png", PNG)
    address = f"/api/files/{file['id']}/content?key={key}"
    assert (await client.get(address)).headers["cross-origin-resource-policy"] == "same-origin"
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    assert (await client.get(address)).headers["cross-origin-resource-policy"] == "cross-origin"


# ---- who may ----


async def test_somebody_who_is_not_signed_in_gets_nothing(visitor, runtime):
    file = await save(runtime, File(user_id="local", name="a.txt", storage_path="x", status="ready"))
    one = f"/api/files/{file.id}"
    for method, path in (
        *(("POST", "/api/files"), ("GET", "/api/files"), ("GET", one), ("PATCH", one), ("DELETE", one)),
        *(("GET", f"{one}/text"), ("GET", f"{one}/content"), ("GET", f"{one}/content?key=a.b")),
        ("GET", f"{one}/content?key={appkey.sign('launch', {'user': 'local'}, 60)}"),
        ("GET", f"{one}/content?key={appkey.sign('files', {'user': 'local'}, -1)}"),
        *(("GET", "/api/files/all"), ("POST", f"{one}/use")),
    ):
        assert (await visitor.request(method, path)).status_code == 401, (method, path)


async def test_the_files_of_somebody_else_do_not_exist(client, runtime, key, of_another):
    one = f"/api/files/{of_another.id}"
    chat = await save(runtime, Conversation(user_id="other"))
    project = await save(runtime, Project(user_id="other", name="P"))
    answers = [
        await client.get(one),
        await client.patch(one, json={"name": "mine"}),
        await client.delete(one),
        await client.get(f"{one}/text"),
        await client.get(f"{one}/content?key={key}"),
        await client.get(f"/api/files?project_id={project.id}"),
        await client.post("/api/files", files={"file": ("a", b"x")}, data={"chat_id": str(chat.id)}),
        await client.post("/api/files", files={"file": ("a", b"x")}, data={"project_id": str(project.id)}),
    ]
    assert [answer.status_code for answer in answers] == [404] * 8
    assert (await client.get("/api/files")).json() == []
    async with runtime.db.read() as session:
        assert (await session.get(File, of_another.id)).name == "secret.txt"


async def test_a_file_does_not_move_into_the_project_of_somebody_else(client, runtime):
    project = await save(runtime, Project(user_id="other", name="P"))
    file = await add(client)
    answer = await client.patch(f"/api/files/{file['id']}", json={"project_id": str(project.id)})
    assert answer.status_code == 404


# ---- using a file again ----


@pytest.fixture
def place(client, runtime):
    """Puts a file into a new chat that has a message, or changes that chat."""

    async def place(name: str, data: bytes = b"Hello there.", **chat) -> dict:
        row = Conversation(id=new_id(), user_id="local", title="Garden")
        for field, value in chat.items():
            setattr(row, field, value)
        file = await add(client, name, data, chat_id=str(row.id))
        async with runtime.db.write() as session:
            await session.merge(row)
            message = Message(conversation_id=row.id, user_id="local", role="user", parts=[], content="")
            session.add(message)
            await session.flush()
            (await session.get(Conversation, row.id)).leaf_id = message.id
        return file

    return place


@pytest.fixture
def everywhere(client):
    async def everywhere(**asked) -> list[tuple[str, str | None]]:
        answer = await client.get("/api/files/all", params=asked)
        assert answer.status_code == 200, answer.text
        return [(file["name"], file["place"]) for file in answer.json()["files"]]

    return everywhere


async def test_the_files_of_all_chats_are_found_with_the_place_they_are_in(client, runtime, place, everywhere):
    project = await save(runtime, Project(user_id="local", name="House"))
    await add(client, "library.txt")
    await add(client, "project.txt", project_id=str(project.id))
    await place("beans.txt")
    await place("Übersicht.txt", title=None)
    await place("secret.txt", temporary=True)
    await add(client, "never-sent.txt", chat_id=str(new_id()))
    assert await everywhere() == [
        ("Übersicht.txt", None),
        ("beans.txt", "Garden"),
        ("project.txt", "House"),
        ("library.txt", None),
    ]
    assert await everywhere(in_chats=True) == [("Übersicht.txt", None), ("beans.txt", "Garden")]
    assert await everywhere(text=" übers") == [("Übersicht.txt", None)]
    assert await everywhere(text="U\u0308BERSICHT") == [("Übersicht.txt", None)]
    assert await everywhere(text="nothing like it") == []


async def test_a_file_that_is_in_many_chats_is_listed_once_where_it_came_last(place, everywhere):
    await place("beans.txt", title="Old")
    await place("beans.txt", title="New")
    await place("beans.txt", b"Other words.", title="Another one")
    await place("copy of beans.txt", title="Another name")
    assert await everywhere() == [
        ("copy of beans.txt", "Another name"),
        ("beans.txt", "Another one"),
        ("beans.txt", "New"),
    ]


async def test_a_long_list_of_files_says_that_there_are_more(client):
    for number in range(3):
        await add(client, f"{number}.txt")
    first = (await client.get("/api/files/all?limit=2")).json()
    assert ([file["name"] for file in first["files"]], first["more"]) == (["2.txt", "1.txt"], True)
    assert set(first["files"][0]) == FIELDS | {"place"}
    assert (await client.get("/api/files/all?limit=3")).json()["more"] is False


async def test_a_file_of_another_chat_is_copied_and_stays_when_that_chat_goes(client, runtime, place):
    old, chat = await place("beans.txt", b"Water the beans in the evening."), new_id()
    answer = await client.post(f"/api/files/{old['id']}/use", json={"chat_id": str(chat)})
    assert answer.status_code == 200, answer.text
    new = answer.json()
    assert (new["name"], new["chat_id"], new["status"]) == ("beans.txt", str(chat), "ready")
    assert new["id"] != old["id"] and new["created_at"] > old["created_at"]
    again = (await client.post(f"/api/files/{new['id']}/use", json={"chat_id": str(chat)})).json()
    assert again["id"] == new["id"]  # it is there already

    await client.post("/api/chats/delete", json={"ids": [old["chat_id"]]})
    assert (await client.get(f"/api/files/{old['id']}")).status_code == 404
    assert (await client.get(f"/api/files/{new['id']}/text")).json()["text"] == "Water the beans in the evening."
    async with runtime.db.read() as session:
        row = await session.get(File, uuid.UUID(new["id"]))
        assert await runtime.storage.get(row.storage_path) == b"Water the beans in the evening."
        passages = await session.scalars(select(Chunk.content).where(Chunk.file_id == row.id))
        assert list(passages) == ["Water the beans in the evening."]


async def test_a_file_that_is_used_twice_in_a_chat_is_copied_once(client, place):
    old, chat = await place("beans.txt"), str(new_id())
    use = [client.post(f"/api/files/{old['id']}/use", json={"chat_id": chat}) for _ in range(3)]
    assert len({answer.json()["id"] for answer in await asyncio.gather(*use)} - {old["id"]}) == 1


async def test_a_file_that_the_chat_can_reach_is_used_itself(client, runtime):
    project = await save(runtime, Project(user_id="local", name="House"))
    chat = await save(runtime, Conversation(user_id="local", project_id=project.id))
    outside = await save(runtime, Conversation(user_id="local"))
    library, shared = await add(client, "library.txt"), await add(client, "p.txt", project_id=str(project.id))

    async def used(file, chat) -> bool:
        answer = await client.post(f"/api/files/{file['id']}/use", json={"chat_id": str(chat.id)})
        return answer.json()["id"] == file["id"]

    assert [await used(library, chat), await used(shared, chat), await used(shared, outside)] == [True, True, False]


async def test_a_file_is_not_used_by_or_for_somebody_else(client, runtime, place, of_another):
    theirs = await save(runtime, Conversation(user_id="other"))
    mine = await place("beans.txt")
    to_mine = await client.post(f"/api/files/{of_another.id}/use", json={"chat_id": mine["chat_id"]})
    to_theirs = await client.post(f"/api/files/{mine['id']}/use", json={"chat_id": str(theirs.id)})
    assert [to_mine.status_code, to_theirs.status_code] == [404, 404]
    assert [file["name"] for file in (await client.get("/api/files/all")).json()["files"]] == ["beans.txt"]
