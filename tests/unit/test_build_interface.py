import shutil
import subprocess

import pytest

from scripts import build_interface


@pytest.fixture
def commands(monkeypatch) -> list[tuple[str, str]]:
    """What was run, and in which folder."""
    ran = []
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(subprocess, "run", lambda command, cwd, check: ran.append((" ".join(command), cwd.name)))
    return ran


def test_the_interface_is_built_from_a_clean_install(tmp_path, commands):
    (tmp_path / "frontend").mkdir()
    build_interface.build(tmp_path / "frontend")
    assert commands == [("/bin/npm ci --no-audit --no-fund", "frontend"), ("/bin/npm run build", "frontend")]


def test_a_source_package_has_it_already(tmp_path, commands):
    build_interface.build(tmp_path / "frontend")
    assert commands == []


def test_without_npm_it_says_what_to_install(tmp_path, monkeypatch):
    (tmp_path / "frontend").mkdir()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="Install Node 24"):
        build_interface.build(tmp_path / "frontend")


@pytest.mark.parametrize(("version", "count"), [("editable", 0), ("standard", 2)])
def test_only_packages_build_it(tmp_path, commands, version, count):
    (tmp_path / "frontend").mkdir()
    hook = build_interface.InterfaceHook(str(tmp_path), {}, None, None, str(tmp_path), "wheel")
    hook.initialize(version, {})
    assert len(commands) == count
