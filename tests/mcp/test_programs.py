"""Programs that are tool servers: finding them, what they get to know, and ending all of what they started."""

import asyncio
import os
import subprocess
import sys

import pytest

from app.mcp import programs
from app.mcp.programs import Log, Program, Unusable

on_posix = pytest.mark.skipif(sys.platform == "win32", reason="Windows ends whole trees by itself")


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty home folder, and a Podium that was started without the shell's PATH."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "nothing"))
    return tmp_path


def install(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\necho hello\n")
    path.chmod(0o755)
    return str(path)


# ---- finding ----


def test_a_program_is_found_without_the_shells_path(home):
    tool = install(home / ".local" / "bin" / "podium-test-tool")
    assert programs.find("podium-test-tool", str(home)) == tool


def test_the_path_of_the_shell_comes_first(home, monkeypatch):
    install(home / ".local" / "bin" / "podium-test-tool")
    chosen = install(home / "mine" / "podium-test-tool")
    monkeypatch.setenv("PATH", str(home / "mine"))
    assert programs.find("podium-test-tool", str(home)) == chosen


def test_of_several_node_versions_the_newest_is_taken(home):
    for version in ("v9.1.0", "v22.3.0", "v20.11.1"):
        install(home / ".nvm" / "versions" / "node" / version / "bin" / "podium-test-node")
    assert "v22.3.0" in programs.find("podium-test-node", str(home))


def test_python_is_found_under_its_other_name(home, monkeypatch):
    monkeypatch.setattr(programs, "search_path", lambda: str(home / "bin"))
    python = install(home / "bin" / "python3")
    assert programs.find("python", str(home)) == python


def test_a_command_can_name_a_file(home):
    script = install(home / "servers" / "mine.sh")
    assert programs.find(script, "/") == script
    assert programs.find("~/servers/mine.sh", "/") == script
    assert programs.find("${HOME}/servers/mine.sh", "/") == script
    assert os.path.samefile(programs.find("./mine.sh", str(home / "servers")), script)


def test_what_is_missing_is_named_with_what_to_install(home, monkeypatch):
    monkeypatch.setattr(programs, "search_path", lambda: str(home))
    with pytest.raises(Unusable, match=r"^Command not found: npx\. Install Node\.js to get it\.$"):
        programs.find("npx", str(home))
    with pytest.raises(Unusable, match=r"^Command not found: some-server\.$"):
        programs.find("some-server", str(home))


# ---- what a program gets to know ----


def program(*args: str, env=(), cwd=None) -> Program:
    return Program(sys.executable, list(args), dict(env), cwd, Log())


def test_a_program_gets_its_own_variables_and_a_path_to_find_others():
    assert program(env={"KEY": "1"}).env["KEY"] == "1"
    assert set(program(env={"KEY": "1"}).env) == {"KEY", "PATH"}
    assert program(env={"PATH": "/mine"}).env["PATH"] == "/mine"


def test_a_program_starts_in_the_home_folder_unless_told_otherwise(home):
    assert program().cwd == str(home)
    (home / "notes").mkdir()
    assert program(cwd="~/notes").cwd == str(home / "notes")


def test_a_folder_that_is_gone_is_named(home):
    with pytest.raises(Unusable, match="^The folder .*notes does not exist"):
        program(cwd="~/notes")


def test_an_argument_that_windows_would_tear_apart_is_refused(home):
    batch = install(home / "npx.cmd")
    Program(batch, ["mcp-remote", "https://a.example/?a=1"], {}, None, Log())
    for argument in ("https://a.example/?a=1&b=2", "%PATH%"):
        with pytest.raises(Unusable, match="npx.cmd with"):
            Program(batch, ["mcp-remote", argument], {}, None, Log())


def test_the_home_folder_is_filled_in_where_a_shell_would_do_it(home):
    filled = program("~/a/", "${userHome}/b", "--root=$HOME/c", "a~/b", env={"X": "${HOME}"})
    assert filled.args[-4:] == [f"{home}/a/", f"{home}/b", f"--root={home}/c", "a~/b"]
    assert filled.env["X"] == str(home)


# ---- what was confirmed ----


def test_a_fingerprint_stands_for_the_command_and_the_names_of_its_variables():
    print_of = programs.fingerprint
    same = print_of("npx", ["-y", "a"], ["KEY", "PORT"], None)
    assert len(same) == 64
    assert same == print_of("npx", ["-y", "a"], ["PORT", "KEY"], None)
    others = [
        print_of("node", ["-y", "a"], ["KEY", "PORT"], None),
        print_of("npx", ["-y", "b"], ["KEY", "PORT"], None),
        print_of("npx", ["-y a"], ["KEY", "PORT"], None),
        print_of("npx", ["-y", "a"], ["KEY"], None),
        print_of("npx", ["-y", "a"], ["KEY", "PORT"], "/srv"),
    ]
    assert len({same, *others}) == 6


# ---- its log, and its end ----


async def lines_of(code: str, secrets=()) -> list[str]:
    """Runs some Python as a program until it ends, and gives what it wrote."""
    log = Log()
    log.hide(secrets)
    started = Program(sys.executable, ["-c", code], {}, None, log)
    with started.stderr() as errors:
        process = await asyncio.create_subprocess_exec(
            started.command, *started.args, stderr=errors, start_new_session=True
        )
        await process.wait()
    await started.end()
    return log.lines


async def test_the_log_keeps_the_last_lines():
    lines = await lines_of("import sys\nfor n in range(300): print('line', n, file=sys.stderr)")
    assert (lines[0], lines[-1], len(lines)) == ("line 100", "line 299", 200)


async def test_the_log_never_shows_the_value_of_a_variable():
    code = "import sys; print('key is hunter2-secret on port 80', file=sys.stderr)"
    assert await lines_of(code, ["hunter2", "Bearer hunter2-secret", "80"]) == ["key is [hidden] on port 80"]


async def test_the_log_survives_odd_output():
    lines = await lines_of("import sys; sys.stderr.buffer.write(b'\\xff\\n\\n' + b'x' * 10_000 + b'\\nend')")
    assert (lines[0], len(lines[1]), lines[2]) == ("\ufffd", 2_000, "end")


@on_posix
async def test_what_a_program_started_ends_with_it():
    code = "import subprocess, sys; print(subprocess.Popen(['sleep', '60']).pid, file=sys.stderr)"
    [child] = await lines_of(code)
    assert not is_running(int(child))


@on_posix
async def test_what_does_not_want_to_end_is_ended_anyway():
    stubborn = "trap '' TERM; echo ready; while true; do sleep 1; done"
    code = f"""
import subprocess, sys
child = subprocess.Popen(["sh", "-c", {stubborn!r}], stdout=subprocess.PIPE)
child.stdout.readline()
print(child.pid, file=sys.stderr)
"""
    [child] = await lines_of(code)
    assert not is_running(int(child))


async def test_a_program_that_never_started_ends_quietly():
    never = program()
    with never.stderr():
        pass
    await never.end()


def is_running(pid: int) -> bool:
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")
