"""Where file contents live: a folder on this computer, or S3 when hosted.

Contents are stored under their own hash, so copies of a file (a branched chat, the same picture
twice) take no extra room. A stored file is therefore shared: delete it only when no row names it.
"""

import asyncio
import hashlib
import os
import secrets
from pathlib import Path
from typing import Protocol

from app import paths
from app.config import settings


class Storage(Protocol):
    async def put(self, user_id: str, data: bytes) -> str:
        """Store and return the path to find it by."""
        ...

    async def get(self, path: str) -> bytes: ...

    async def delete(self, path: str) -> None:
        """Deleting something that is not there is fine."""
        ...


class FolderStorage:
    def __init__(self, folder: Path):
        self.folder = paths.private_dir(folder)

    def locate(self, path: str) -> Path:
        file = (self.folder / path).resolve()
        if not file.is_relative_to(self.folder.resolve()):
            raise ValueError(f"{path!r} is outside the files folder")
        return file

    async def put(self, user_id: str, data: bytes) -> str:
        return await asyncio.to_thread(self._write, data)

    async def get(self, path: str) -> bytes:
        return await asyncio.to_thread(self.locate(path).read_bytes)

    async def delete(self, path: str) -> None:
        await asyncio.to_thread(self.locate(path).unlink, missing_ok=True)

    def _write(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        path = f"{digest[:2]}/{digest}"
        file = self.locate(path)
        if not file.exists():
            paths.private_dir(file.parent)
            draft = paths.private_file(file.with_name(f"{digest}.{secrets.token_hex(4)}"))
            draft.write_bytes(data)
            os.replace(draft, file)  # a crash leaves a draft behind, never half a file under a real name
        return path


class S3Storage:
    def __init__(self, bucket: str, region: str):
        import boto3

        self.bucket = bucket
        self.client = boto3.client("s3", region_name=region)

    async def put(self, user_id: str, data: bytes) -> str:
        path = f"{user_id}/{hashlib.sha256(data).hexdigest()}"
        await asyncio.to_thread(self.client.put_object, Bucket=self.bucket, Key=path, Body=data)
        return path

    async def get(self, path: str) -> bytes:
        return await asyncio.to_thread(self._read, path)

    async def delete(self, path: str) -> None:
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=path)

    def _read(self, path: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=path)["Body"].read()
        except self.client.exceptions.NoSuchKey as error:
            raise FileNotFoundError(path) from error


def make_storage(data_dir: Path) -> Storage:
    if settings.hosted and settings.s3_bucket_name:
        return S3Storage(settings.s3_bucket_name, settings.aws_default_region)
    return FolderStorage(data_dir / "files")
