"""Settings from the environment. Every default works on a personal computer."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from platformdirs import user_data_dir
from pydantic_settings import BaseSettings, SettingsConfigDict

# Never the current folder: that can be somebody's project, and its .env could choose the key that signs sessions.
ENV_FILE = Path(os.environ.get("PODIUM_DATA_DIR") or user_data_dir("podium", appauthor=False)) / ".env"


def host_name(host: str) -> str:
    """The name in a Host header, without the port. An IPv6 address has colons of its own, and stands in brackets."""
    return host.lower() if host.endswith("]") else host.lower().rsplit(":", 1)[0]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # --- Podium on your computer ---
    podium_mode: Literal["local", "hosted"] | None = None  # unset: hosted when Clerk is configured
    podium_data_dir: Path | None = None
    podium_host: str = "127.0.0.1"
    podium_port: int = 7635
    podium_password: str = ""  # needed before Podium listens on anything but this computer
    podium_allowed_hosts: str = ""  # names this Podium is reached by, comma separated. IP addresses need no entry.
    podium_database_url: str = ""  # another database than the file in the data folder
    podium_secret_key: str = ""  # replaces the key file, for installs that share one database

    # --- Hosted Podium: storage ---
    database_url: str = ""
    s3_bucket_name: str = ""
    aws_default_region: str = "us-east-1"
    kms_key_id: str = ""

    # --- Hosted Podium: people ---
    clerk_jwks_url: str = ""
    guest_jwt_secret: str = ""  # openssl rand -hex 32
    guest_session_duration_hours: int = 24
    guest_max_messages_per_session: int = 20

    # --- Hosted Podium: what guests chat with, on the server's own key ---
    openai_api_key: str = ""
    chat_model: str = "gpt-6-luna"

    @property
    def hosted(self) -> bool:
        if self.podium_mode:
            return self.podium_mode == "hosted"
        return bool(self.clerk_jwks_url)

    @property
    def allowed_hosts(self) -> list[str]:
        """Names without ports, since the port is not what a rebinding attack changes."""
        return [host_name(name.strip()) for name in self.podium_allowed_hosts.split(",") if name.strip()]

    def resolve_database_url(self, data_dir: Path) -> str:
        """The database to open.

        Local mode ignores DATABASE_URL on purpose: many developers have one in their shell, and it
        belongs to another project.
        """
        if self.podium_database_url:
            return self.podium_database_url
        if not self.hosted:
            return f"sqlite+aiosqlite:///{data_dir / 'podium.db'}"
        if not self.database_url:
            raise ValueError("Hosted mode needs DATABASE_URL.")
        return self.database_url


def environment_value(name: str) -> str:
    """A variable from the shell, else from the .env file in the data folder. Empty when it is in neither.

    `KEY= # your key here` is how example files mark an empty value, but dotenv returns the comment.
    """
    value = os.environ.get(name) or _env_file().get(name) or ""
    return "" if value.startswith("#") else value.strip()


def _env_file() -> dict[str, str | None]:
    try:
        about = ENV_FILE.stat()
    except OSError:
        return {}
    return _read(ENV_FILE, about.st_mtime_ns, about.st_size)


@lru_cache(maxsize=1)
def _read(file: Path, _changed: int, _size: int) -> dict[str, str | None]:
    """Again only after a change: it takes a millisecond, and every message asks for several variables."""
    return dotenv_values(file)


settings = Settings()
