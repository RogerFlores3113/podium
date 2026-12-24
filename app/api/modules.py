"""Modules that people write themselves: each file in `modules` in the data folder adds one to the interface.

They run inside the page and can do whatever the person can do there. That is why only the person's own computer
has them, and why the interface loads none before the person has switched it on.
"""

import re
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app import appkey
from app.api.deps import App, Me
from app.auth import files_purpose
from app.config import settings
from app.errors import not_found, signed_out

router = APIRouter(tags=["modules"])

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}")


class OwnModule(BaseModel):
    name: str  # of its file, without the ending
    version: str  # another one after every change


class OwnModules(BaseModel):
    folder: str  # where to put them
    modules: list[OwnModule]


@router.get("/modules")
def own_modules(app: App, _me: Me) -> OwnModules:
    folder = _folder(app.data_dir)
    files = sorted(file for file in folder.glob("*.js") if _NAME.fullmatch(file.stem) and file.is_file())
    found = [OwnModule(name=file.stem, version=str(file.stat().st_mtime_ns)) for file in files]
    return OwnModules(folder=str(folder), modules=found)


@router.get("/modules/{name}.js", response_class=FileResponse)
def own_module(name: str, app: App, key: str = "") -> FileResponse:
    """The file. A browser loads scripts without a header, so `key` is the files_key of GET /me."""
    if appkey.verify(files_purpose(), key) is None:
        raise signed_out()
    file = _folder(app.data_dir) / f"{name}.js"
    if not _NAME.fullmatch(name) or not file.is_file():
        raise not_found("module")
    return FileResponse(file, media_type="text/javascript", headers={"Cache-Control": "no-cache"})


def _folder(data_dir: Path) -> Path:
    if settings.hosted:
        raise not_found("address")
    return data_dir / "modules"
