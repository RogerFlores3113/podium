"""Contents of files: found again by their hash, stored once, and never outside their folder."""

import hashlib
import io
import stat
import sys

import pytest

from app.config import settings
from app.services.storage import FolderStorage, S3Storage, make_storage

HASH = hashlib.sha256(b"hello").hexdigest()


@pytest.fixture
def storage(tmp_path) -> FolderStorage:
    return FolderStorage(tmp_path / "files")


async def test_what_is_stored_comes_back(storage):
    path = await storage.put("local", b"hello")
    assert await storage.get(path) == b"hello"
    assert path == f"{HASH[:2]}/{HASH}"


async def test_the_same_contents_are_stored_once(storage):
    assert await storage.put("local", b"hello") == await storage.put("local", b"hello")
    assert [file.name for file in storage.folder.rglob("*") if file.is_file()] == [HASH]


async def test_the_storage_knows_what_it_holds(storage):
    path = await storage.put("local", b"hello")
    assert await storage.holds(path)
    await storage.delete(path)
    assert not await storage.holds(path)


async def test_half_a_file_that_a_power_cut_left_is_replaced_by_the_next_copy(storage):
    path = await storage.put("local", b"hello")
    storage.locate(path).write_bytes(b"he")
    await storage.put("local", b"hello")
    assert await storage.get(path) == b"hello"


async def test_a_full_disk_is_not_filled_with_half_files(storage, monkeypatch):
    def fail(_file):
        raise OSError("No space left on device")

    monkeypatch.setattr("os.fsync", fail)
    with pytest.raises(OSError, match="space"):
        await storage.put("local", b"hello")
    assert [file for file in storage.folder.rglob("*") if file.is_file()] == []


async def test_deleting_twice_is_fine(storage):
    path = await storage.put("local", b"hello")
    await storage.delete(path)
    await storage.delete(path)
    with pytest.raises(FileNotFoundError):
        await storage.get(path)


@pytest.mark.parametrize("path", ["../secret", "/etc/passwd", "ab/../../secret"])
async def test_a_path_out_of_the_folder_is_refused(storage, path):
    with pytest.raises(ValueError, match="outside"):
        await storage.get(path)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such permissions")
async def test_only_the_owner_can_read_a_stored_file(storage):
    file = storage.locate(await storage.put("local", b"hello"))
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700


def test_a_personal_podium_stores_in_its_data_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "s3_bucket_name", "bucket")
    assert make_storage(tmp_path).folder == tmp_path / "files"


async def test_a_hosted_podium_keeps_the_files_of_each_person_apart_in_a_bucket(tmp_path, monkeypatch):
    class Client:
        def __init__(self):
            self.objects = {}

        def put_object(self, Bucket, Key, Body):
            self.objects[Bucket, Key] = Body

        def get_object(self, Bucket, Key):
            if (Bucket, Key) not in self.objects:
                raise self.exceptions.NoSuchKey
            return {"Body": io.BytesIO(self.objects[Bucket, Key])}

        def delete_object(self, Bucket, Key):
            self.objects.pop((Bucket, Key), None)

        class exceptions:
            NoSuchKey = type("NoSuchKey", (Exception,), {})

    client = Client()
    monkeypatch.setattr("boto3.client", lambda _service, region_name: client)
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    monkeypatch.setattr(settings, "s3_bucket_name", "bucket")
    storage = make_storage(tmp_path)
    assert isinstance(storage, S3Storage)
    path = await storage.put("ann", b"hello")
    assert client.objects == {("bucket", f"ann/{HASH}"): b"hello"}
    assert await storage.put("bob", b"hello") != path
    assert (await storage.holds(path), await storage.holds("ann/else")) == (True, False)
    assert await storage.get(path) == b"hello"
    await storage.delete(path)
    with pytest.raises(FileNotFoundError):
        await storage.get(path)
