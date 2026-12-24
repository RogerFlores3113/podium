"""Where Podium keeps its data on this computer."""

import os
from pathlib import Path

from filelock import FileLock
from platformdirs import user_data_dir

from app.config import settings


def private_dir(path: Path) -> Path:
    """Create a folder that only its owner can open."""
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    if os.name != "nt" and path.stat().st_mode & 0o077:
        path.chmod(0o700)
    return path


def private_file(path: Path) -> Path:
    """Create an empty file that only its owner can read, if it does not exist yet."""
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    return path


def data_dir() -> Path:
    """The folder with the database, files and app key.

    `PODIUM_DATA_DIR` if set, else the platform's own place, for example
    `~/Library/Application Support/podium` or `~/.local/share/podium`.
    """
    return private_dir(settings.podium_data_dir or Path(user_data_dir("podium", appauthor=False)))


def folder_lock() -> FileLock:
    """Held by the Podium that uses the data folder. The system lets go of it however that one ends."""
    return FileLock(data_dir() / "podium.lock")
