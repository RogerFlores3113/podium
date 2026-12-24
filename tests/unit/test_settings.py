"""How Podium decides which mode it runs in and which database it opens."""

from pathlib import Path

import pytest

from app import config
from app.config import Settings, environment_value


def make(**values) -> Settings:
    return Settings(_env_file=None, **values)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in ("CLERK_JWKS_URL", "PODIUM_MODE", "DATABASE_URL", "PODIUM_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)


def test_a_fresh_computer_runs_in_local_mode():
    assert make().hosted is False


def test_sign_in_settings_turn_on_hosted_mode():
    assert make(clerk_jwks_url="https://clerk.example/jwks").hosted is True


def test_an_explicit_mode_wins_over_sign_in_settings():
    assert make(clerk_jwks_url="https://clerk.example/jwks", podium_mode="local").hosted is False
    assert make(podium_mode="hosted").hosted is True


def test_local_mode_never_touches_a_database_url_meant_for_something_else():
    url = make(database_url="postgresql://prod.example/app").resolve_database_url(Path("/data"))
    assert url == "sqlite+aiosqlite:////data/podium.db"


def test_local_mode_uses_podiums_own_database_setting():
    chosen = make(podium_database_url="sqlite+aiosqlite:///elsewhere.db")
    assert chosen.resolve_database_url(Path("/data")) == "sqlite+aiosqlite:///elsewhere.db"


def test_hosted_mode_uses_database_url():
    hosted = make(podium_mode="hosted", database_url="postgresql+asyncpg://db/app")
    assert hosted.resolve_database_url(Path("/data")) == "postgresql+asyncpg://db/app"


def test_hosted_mode_without_a_database_stops_with_a_reason():
    with pytest.raises(ValueError, match="DATABASE_URL"):
        make(podium_mode="hosted").resolve_database_url(Path("/data"))


def test_extra_host_names_are_a_comma_separated_list():
    assert make(podium_allowed_hosts="podium.lan, desk.local:7635").allowed_hosts == ["podium.lan", "desk.local"]
    assert make(podium_allowed_hosts="[fd00::1], [fd00::2]:7635").allowed_hosts == ["[fd00::1]", "[fd00::2]"]
    assert make().allowed_hosts == []


def test_the_env_file_is_read_again_only_after_it_has_changed(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=first\n")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    read, usual = [], config.dotenv_values
    monkeypatch.setattr(config, "dotenv_values", lambda file: read.append(file) or usual(file))
    assert [environment_value("GROQ_API_KEY") for _ in range(3)] == ["first"] * 3
    assert len(read) == 1
    env_file.write_text("GROQ_API_KEY=the second one\n")
    assert environment_value("GROQ_API_KEY") == "the second one"
    env_file.unlink()
    assert environment_value("GROQ_API_KEY") == ""


def test_a_key_is_found_in_the_environment_or_the_env_file(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=from-file\nMISTRAL_API_KEY= # add yours here\n")
    monkeypatch.setattr(config, "ENV_FILE", env_file)
    monkeypatch.setenv("XAI_API_KEY", "from-shell")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("MISTRAL_API_KEY", raising=False)
    assert environment_value("XAI_API_KEY") == "from-shell"
    assert environment_value("GROQ_API_KEY") == "from-file"
    assert environment_value("MISTRAL_API_KEY") == ""
    assert environment_value("NOT_SET_ANYWHERE") == ""
