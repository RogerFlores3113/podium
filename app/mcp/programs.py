"""Programs that are tool servers: finding them, what they get to know, and ending all of what they started."""

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import threading
from collections import deque
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from glob import glob
from pathlib import Path
from typing import BinaryIO

LINES = 200
LINE = 2_000  # characters

# Where installers put programs. A Podium that was started from a menu or as a service has a short PATH without them.
_USUAL_FOLDERS = {
    "posix": [
        "~/.local/bin",
        "~/bin",
        "/opt/homebrew/bin",
        "/home/linuxbrew/.linuxbrew/bin",
        "/usr/local/bin",
        "/opt/local/bin",
        "/usr/bin",
        "/bin",
        "/snap/bin",
        "~/.volta/bin",
        "~/.asdf/shims",
        "~/.local/share/mise/shims",
        "~/.nvm/versions/node/*/bin",
        "~/.local/share/fnm/node-versions/*/installation/bin",
        "~/Library/Application Support/fnm/node-versions/*/installation/bin",
        "~/.pyenv/shims",
        "~/.cargo/bin",
        "~/.bun/bin",
        "~/.deno/bin",
        "~/go/bin",
        "~/.docker/bin",
        "~/.orbstack/bin",
        "/Applications/Docker.app/Contents/Resources/bin",
    ],
    "nt": [
        r"~\.local\bin",
        r"%APPDATA%\npm",
        r"%ProgramFiles%\nodejs",
        r"%LOCALAPPDATA%\Volta\bin",
        r"%LOCALAPPDATA%\Programs\Python\Python*",
        r"%LOCALAPPDATA%\Programs\Python\Python*\Scripts",
        r"~\scoop\shims",
        r"%ProgramData%\chocolatey\bin",
        r"~\.cargo\bin",
        r"~\.bun\bin",
        r"~\.deno\bin",
        r"%ProgramFiles%\Docker\Docker\resources\bin",
    ],
}
_COMES_WITH = {
    "npx": "Node.js",
    "node": "Node.js",
    "npm": "Node.js",
    "uvx": "uv",
    "uv": "uv",
    "docker": "Docker",
    "python": "Python",
    "python3": "Python",
    "bunx": "Bun",
    "bun": "Bun",
    "deno": "Deno",
}


class Unusable(Exception):
    """What the person entered cannot work. The text tells them why."""


class Log:
    """The last lines a server wrote. The person sees them, so the values of its variables are hidden."""

    def __init__(self) -> None:
        self._lines: deque[str] = deque(maxlen=LINES)
        self._secrets: list[str] = []

    def hide(self, secrets: Iterable[str]) -> None:
        """What must not show up from now on."""
        words = {word for value in secrets for word in [value, *value.split()]}  # "Bearer abc" may be quoted as "abc"
        # Hiding a short value like "80" or "true" would only make the log unreadable.
        self._secrets = sorted((word for word in words if len(word) > 5), key=len, reverse=True)

    @property
    def lines(self) -> list[str]:
        return list(self._lines)

    def add(self, line: str) -> None:
        for secret in self._secrets:
            line = line.replace(secret, "[hidden]")
        if line.strip():
            self._lines.append(line[:LINE])


class Program:
    """One start of a command. Raises Unusable when there is nothing to start."""

    def __init__(self, command: str, args: list[str], env: dict[str, str], cwd: str | None, log: Log) -> None:
        self.cwd = os.path.join(os.path.expanduser("~"), _with_home(cwd or "~"))
        if not Path(self.cwd).is_dir():
            raise Unusable(f"The folder {self.cwd} does not exist. Choose another one for this server.")
        self.command = find(command, self.cwd)
        self.args = [_with_home(arg) for arg in args]
        _refuse_what_cmd_would_change(self.command, self.args)
        self.env = {"PATH": search_path()} | {name: _with_home(value) for name, value in env.items()}
        if os.name == "posix":
            self._announce_group()
        self._log = log
        self._group: int | None = None
        self._group_known = threading.Event()
        self._reader: threading.Thread | None = None

    def _announce_group(self) -> None:
        """Has a shell write down the number of the process before it becomes the program.

        The SDK does not tell the number, and it leaves children behind when their parent ends by itself.
        """
        self.args = ["-c", 'echo $$ >&2; exec "$@"', "sh", self.command, *self.args]
        self.command = "/bin/sh"

    @contextmanager
    def stderr(self) -> Iterator[BinaryIO]:
        """The file the program writes its errors to. Whatever arrives there goes to the log."""
        reading, writing = os.pipe()
        # A thread, because Windows cannot wait for a plain pipe in the event loop.
        self._reader = threading.Thread(target=self._read, args=[reading], daemon=True)
        self._reader.start()
        with open(writing, "wb") as errors:
            yield errors

    def _read(self, reading: int) -> None:
        with open(reading, "rb") as errors:
            if os.name == "posix":
                first = errors.readline()
                self._group = int(first) if first.strip().isdigit() else None
            self._group_known.set()
            for line in iter(lambda: errors.readline(64_000), b""):
                self._log.add(line.decode(errors="replace").rstrip())

    async def end(self) -> None:
        """Ends what the program left behind, and waits for its last words."""
        if self._reader is None:
            return
        await asyncio.to_thread(self._group_known.wait, 1)
        if self._group:
            await _end_group(self._group)
        await asyncio.to_thread(self._reader.join, 1)


async def _end_group(group: int) -> None:
    """Asks everybody to end, and insists after a second."""
    left = _signal(group, signal.SIGTERM)
    for _ in range(100):
        if not left:
            return
        await asyncio.sleep(0.01)
        left = _signal(group, 0)
    _signal(group, signal.SIGKILL)


def _signal(group: int, sign: int) -> bool:
    """False when nobody of the group is left."""
    try:
        os.killpg(group, sign)
    except OSError:
        return False
    return True


def find(command: str, folder: str) -> str:
    """The full path of a program. A relative one counts from the folder it will be started in."""
    command = _with_home(command)
    if re.search(r"[\\/]", command):
        found = shutil.which(Path(folder, command))
    else:
        found = shutil.which(command, path=search_path())
        if not found and command == "python":  # many systems only have this name
            found = shutil.which("python3", path=search_path())
    if not found:
        source = _COMES_WITH.get(command)
        raise Unusable(f"Command not found: {command}." + (f" Install {source} to get it." if source else ""))
    return str(found)


def _refuse_what_cmd_would_change(command: str, args: list[str]) -> None:
    """Windows gives batch files, such as npx.cmd, to cmd.exe. That one ends an argument at & and fills in %names%."""
    if not command.lower().endswith((".cmd", ".bat")):
        return
    for arg in args:
        if sign := next((sign for sign in '&|<>^%"' if sign in arg), None):
            raise Unusable(f"Windows cannot start {Path(command).name} with {arg}, because of the {sign} in it.")


def search_path() -> str:
    """The folders of PATH, and after them the usual ones. Of several versions, the newest comes first."""
    folders = [folder for folder in os.environ.get("PATH", "").split(os.pathsep) if folder]
    for pattern in _USUAL_FOLDERS[os.name]:
        folders += sorted(glob(os.path.expandvars(os.path.expanduser(pattern))), key=_numbers, reverse=True)
    return os.pathsep.join(folders)


def _numbers(path: str) -> list[int]:
    return [int(number) for number in re.findall(r"\d+", path)]


def _with_home(text: str) -> str:
    """Fills in the home folder, as the shell or the editor would have done for which the text was written."""
    home = os.path.expanduser("~")
    return re.sub(r"\$\{(?:HOME|userHome)\}|\$HOME\b", lambda _: home, os.path.expanduser(text))


def fingerprint(command: str, args: list[str], names: Iterable[str], cwd: str | None) -> str:
    """Stands for exactly what the person agreed to run. The values of variables may change without asking."""
    return hashlib.sha256(json.dumps([command, args, sorted(names), cwd]).encode()).hexdigest()
