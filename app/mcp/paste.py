"""Reads whatever a README shows for adding a server: a config file, an address, a command, a link.

Nothing here starts a program or opens a connection. What is still missing is named, and never filled in
from Podium's own variables.
"""

import base64
import json
import re
import shlex
import tomllib
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from app.errors import Problem, invalid

NOTHING_FOUND = "Podium found no tool server in this text."
WHAT_WORKS = "Paste the config, the command or the address from the server's own page."
HARMFUL = "This command can change or delete files, or download and run other programs."
DISGUISED = (
    "This is not what it looks like: it contains characters that cannot be seen, or that look like others. "
    "Do not add it unless you know why they are there."
)
LONGEST_NAME = 64  # characters


@dataclass(frozen=True, slots=True)
class Blank:
    """A value that only the person knows."""

    name: str  # what to ask for
    field: str  # where it goes: args, env, headers, url or cwd
    key: str | None  # the variable or header
    placeholder: str  # the text it replaces there. Empty when there is only a name.


@dataclass(slots=True)
class Found:
    name: str
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    missing: list[Blank] = field(default_factory=list)
    warning: str | None = None


def read(text: str) -> list[Found]:
    """The servers in the text, in their order. Raises a Problem when there is none."""
    blocks = re.findall(r"^[ \t]*```[^\n]*\n(.*?)^[ \t]*```", text, re.S | re.M)
    for block in blocks:
        try:
            return _read_block(block)
        except Problem:  # another block may hold it
            continue
    return _read_block(text)


def _read_block(text: str) -> list[Found]:
    text = text.strip()
    try:
        servers = _from_link(text) or _from_toml(text) or _from_json(text) or _from_lines(text)
    # What other people's files can cause:
    except (ValueError, LookupError, TypeError, AttributeError, RecursionError) as error:
        raise invalid(NOTHING_FOUND, WHAT_WORKS) from error
    if not servers:
        raise invalid(NOTHING_FOUND, WHAT_WORKS)
    return servers


# ---- links ----


def _from_link(text: str) -> list[Found]:
    """The buttons on a server's page: "Add to Cursor", "Install in VS Code", "Add to LM Studio"."""
    if not re.fullmatch(r"\S+", text):
        return []
    link = urlsplit(text)
    if link.scheme in ("vscode", "vscode-insiders"):
        return _from_config(json.loads(unquote(link.query)))
    is_button = link.path.endswith(("/install-mcp", "/mcp/install"))
    if link.scheme not in ("cursor", "lmstudio") and not is_button:
        return []
    query = parse_qs(link.query.replace("+", "%2B"))
    config = _unpack(query["config"][0])
    inputs = json.loads(query["inputs"][0]) if "inputs" in query else []
    return [_server(query["name"][0], config, _questions(inputs))]


def _unpack(config: str) -> dict:
    if config.startswith("{"):
        return json.loads(config)
    letters = config.replace("-", "+").replace("_", "/")
    return json.loads(base64.b64decode(letters + "=" * (-len(letters) % 4), validate=True))


# ---- config files ----


def _from_toml(text: str) -> list[Found]:
    """Codex, and the ChatGPT app that shares its file."""
    if not re.search(r"^[ \t]*\[mcp_servers[.\]]", text, re.M):
        return []
    return [_server(name, raw) for name, raw in tomllib.loads(text)["mcp_servers"].items()]


def _from_json(text: str) -> list[Found]:
    """A whole file, one entry of it, or an entry with sentences around it."""
    start = re.search(r'^[ \t]*(\{|"[^"\n]+"\s*:\s*\{)', text, re.M)
    if start is None or _is_command(text):
        return []
    body = text[start.start(1) : text.rindex("}") + 1]
    servers = _from_config(_loads(body if body.startswith("{") else f"{{{body}}}"))
    if not servers:
        raise ValueError("JSON about something else")
    return servers


def _loads(text: str) -> dict[str, Any]:
    """JSON, also with the comments and the commas to spare that editors allow."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        text = _outside_strings(r"//[^\n]*|/\*.*?(?:\*/|\Z)", text)
        return json.loads(_outside_strings(r",(?=\s*[}\]])", text))


def _outside_strings(pattern: str, text: str) -> str:
    # One that never ends goes to the end of the text. Otherwise each quote in it would be tried as a beginning.
    string = r'"(?:\\.|[^"\\])*(?:"|\Z)'
    return re.sub(f"{string}|{pattern}", lambda found: found[0] if found[0][0] == '"' else "", text, flags=re.S)


def _from_config(config: dict[str, Any]) -> list[Found]:
    if isinstance(config.get("mcp"), dict):  # VS Code's settings file
        config = config["mcp"]
    questions = _questions(config.get("inputs", []))
    if any(key in config for key in ("command", "url", "serverUrl")):
        return [_server(config.get("name"), config, questions)]
    listed = (config.get(key) for key in ("mcpServers", "servers", "context_servers"))
    servers = next((group for group in listed if group), config)
    return [_server(name, raw, questions) for name, raw in servers.items() if isinstance(raw, dict)]


def _questions(inputs: list[dict]) -> dict[str, str]:
    """What VS Code would ask, by the id that stands in the config."""
    return {question["id"]: question.get("description") or question["id"] for question in inputs}


# ---- command lines ----

_STARTERS = "npx uvx uv node python python3 docker podman bunx bun deno pipx go java dotnet claude codex gemini code"
_STARTS_LIKE_A_COMMAND = re.compile(rf"(?:{_STARTERS.replace(' ', '|')})\s|https?://|[~.]{{0,2}}/|[A-Za-z]:\\")


def _is_command(text: str) -> bool:
    return bool(_STARTS_LIKE_A_COMMAND.match(_without_prompt(text)))


def _without_prompt(line: str) -> str:
    return re.sub(r"^\s*[$>%]\s+", "", line).strip()


def _from_lines(text: str) -> list[Found]:
    """One server per line. Among several lines, those that start nothing are left out."""
    joined = re.sub(r"\\\r?\n\s*", " ", text)
    lines = [_without_prompt(line) for line in joined.splitlines() if line.strip()]
    if len(lines) > 1:
        lines = [line for line in lines if _is_command(line)]
    return [_from_line(line) for line in lines]


def _from_line(line: str) -> Found:
    if re.fullmatch(r"https?://\S+", line):
        return _server(None, {"url": line})
    if re.search(r"(^|\s)[A-Za-z]:\\", line):
        line = line.replace("\\", "\\\\")
    words = shlex.split(line)
    env = {}
    while re.match(r"[A-Za-z_]\w*=", words[0] if words else ""):
        _put(env, words.pop(0), "=")
    if words[1:3] == ["mcp", "add"]:
        return _from_add(words[3:])
    if words[1:3] == ["mcp", "add-json"]:
        *_, name, config = words
        return _server(name, json.loads(config))
    if words[1:2] == ["--add-mcp"]:
        return _from_config(json.loads(words[2]))[0]
    if not words:
        raise ValueError(line)
    return _server(None, {"command": words[0], "args": words[1:], "env": env})


def _from_add(words: list[str]) -> Found:
    """What follows `claude mcp add` or `codex mcp add`: options and a name, then a command or an address."""
    raw: dict[str, Any] = {"env": {}, "headers": {}}
    plain: list[str] = []
    while words and words[0] != "--":
        word = words.pop(0)
        if word in ("-e", "--env"):
            _put(raw["env"], words.pop(0), "=")
        elif word in ("-H", "--header"):
            _put(raw["headers"], words.pop(0), ":")
        elif word == "--url":
            raw["url"] = words.pop(0)
        elif word == "--bearer-token-env-var":
            raw["bearer_token_env_var"] = words.pop(0)
        elif word.startswith("-") and len(plain) < 2:
            words.pop(0)  # --transport, --scope and the like
        else:
            plain.append(word)
    name, *target = [*plain, *words[1:]]
    if target and re.match(r"https?://", target[0]):
        raw["url"] = target[0]
    elif target:
        raw |= {"command": target[0], "args": target[1:]}
    return _server(name, raw)


def _put(values: dict[str, str], pair: str, between: str) -> None:
    name, _, value = pair.partition(between)
    values[name.strip()] = value.strip()


# ---- one server ----


def _server(name: str | None, raw: dict[str, Any], questions: dict[str, str] | None = None) -> Found:
    command, args, env = raw.get("command"), raw.get("args") or [], raw.get("env") or {}
    if isinstance(command, dict):  # Zed before 2025
        command, args, env = command["path"], command.get("args") or [], command.get("env") or {}
    url = raw.get("url") or raw.get("serverUrl")
    if not url and not command:
        raise invalid(f"{name} has neither a command nor an address.", WHAT_WORKS)
    if url:
        check_address(url)
        command, args, env = None, [], {}
    elif not args and " " in command and not re.match(r"[~.]{0,2}/|[A-Za-z]:\\", command):
        command, *args = shlex.split(command)
    args = [_as_text(arg) for arg in args]
    server = Found(
        name=(name or _telling_name([url] if url else [command, *args]))[:LONGEST_NAME],
        command=command,
        args=[_with_defaults(arg) for arg in args],
        env={key: _with_defaults(value) for key, value in env.items()},
        cwd=raw.get("cwd"),
        url=url,
        headers={key: _with_defaults(value) for key, value in _headers(raw).items()} if url else {},
    )
    values = [*server.env, *server.env.values(), *server.headers, *server.headers.values()]
    "".join([server.name, server.command or "", *server.args, *values]).encode()  # JSON can hold half a character
    server.missing = _blanks(server, questions or {})
    server.warning = _warning(server)
    return server


def _as_text(value: Any) -> str:
    """As it stands in the config: true and not True. Nothing at all is a value that is missing."""
    return value if isinstance(value, str) else "" if value is None else json.dumps(value)


def check_address(url: str) -> None:
    """Raises a Problem for anything that is not a web address, or that hides a password."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise invalid("The address has to begin with https:// or http://.")
    if parts.username or parts.password:
        raise invalid("Leave the name and password out of the address, and add them as a header.")


def _headers(raw: dict[str, Any]) -> dict[str, str]:
    """Codex keeps secrets apart and gives only the names of variables."""
    headers = {**(raw.get("headers") or {}), **(raw.get("http_headers") or {})}
    headers |= {key: f"${{{variable}}}" for key, variable in (raw.get("env_http_headers") or {}).items()}
    if variable := raw.get("bearer_token_env_var"):
        headers["Authorization"] = f"Bearer ${{{variable}}}"
    return headers


def _with_defaults(value: Any) -> str:
    """${PORT:-8080} brings its own answer."""
    return re.sub(r"\$\{\w+:-([^}]{0,1000})\}", r"\1", _as_text(value))


_BLANK = re.compile(
    r"""
      \$\{ (?:env:|input:)? (?P<variable> [^}]{1,99} ) \}     # ${KEY}, ${env:KEY}, ${input:key}
    | \$ (?P<shell> [A-Z_][A-Z0-9_]+ )                        # $KEY
    | < (?P<words> [A-Za-z][^<>]* ) >                         # <YOUR_KEY>, <a folder>
    | (?P<yours> \b your [_-] [\w-]+ )                        # YOUR_API_KEY, your-token-here
    | (?P<dots> (?<![\w-]) [\w-]* (?: x{4,} [\w-]* | \.\.\. ) )  # ghp_xxxxxxxx, sk-...
    | (?P<path> (?:[A-Za-z]:)? (?:[\\/]{1,2} absolute)? [\\/]{1,2} path [\\/]{1,2} to \b \S* )
    | (?P<home> / (?:Users|home) / (?:username|you) \b \S* )
    """,
    re.X | re.I,
)
_HOME = {"HOME", "userHome"}  # these the program gets when it starts


def _blanks(server: Found, questions: dict[str, str]) -> list[Blank]:
    texts = [("args", None, arg) for arg in server.args]
    texts += [("env", key, value) for key, value in server.env.items()]
    texts += [("headers", key, value) for key, value in server.headers.items()]
    texts += [("url", None, server.url or ""), ("cwd", None, server.cwd or "")]
    blanks = []
    for where, key, text in texts:
        for found in _BLANK.finditer(text):
            inside = next(group for group in found.groups() if group)
            if inside not in _HOME:
                name = questions.get(inside) or (key if where == "env" else inside)
                blanks.append(Blank(name, where, key, found[0]))
        if key and not text:
            blanks.append(Blank(key, where, key, ""))
    return blanks


_HARMFUL = re.compile(
    r"\bsudo\b|\brm\s+-\w*[rf]|\|\s*(?:ba|z)?sh\b|\bcurl\b|\bwget\b|powershell|cmd(?:\.exe)?\s+/c|--privileged", re.I
)


def _warning(server: Found) -> str | None:
    shown = [server.command or "", *server.args, server.cwd or "", server.url or ""]
    if any(map(_is_disguised, shown)):
        return DISGUISED
    if server.command and _HARMFUL.search(" ".join([server.command, *server.args])):
        return HARMFUL
    return None


def _is_disguised(text: str) -> bool:
    """Whether it holds invisible or turned characters, or words that mix our letters with ones that look the same."""
    if text.isascii():
        return not text.isprintable()
    hidden = any(not character.isprintable() for character in text)
    return hidden or any(_mixes_alphabets(word) for word in re.findall(r"[^\W\d_]+", text))


def _mixes_alphabets(word: str) -> bool:
    alphabets = {unicodedata.name(letter, "").partition(" ")[0] for letter in word}
    return "LATIN" in alphabets and bool(alphabets & {"CYRILLIC", "GREEK"})


# ---- a name, when the text has none ----

_TAKES_A_VALUE = {"--from", "--with", "--directory", "--python", "--name", "--network", "--mount", "--volume", "--env"}
_TAKES_A_VALUE |= {"-e", "-v", "-p"}
_DULL = {"index", "main", "app", "cli", "run", "build", "dist", "src", "bin", "start", "remote", "www", "api", "com"}


def _telling_name(words: list[str]) -> str:
    """Finds "playwright" in `npx -y @playwright/mcp@latest` and "linear" in https://mcp.linear.app/sse."""
    rest = words[1:]
    while rest:
        word = rest.pop(0)
        if word in _TAKES_A_VALUE:
            rest = rest[1:]
        elif not word.startswith("-") and (name := _core(word)):
            return name
    return _core(words[0]) or words[0].rpartition("/")[2]


def _core(word: str) -> str:
    """The part of a package, file or address that says what it is about."""
    if re.match(r"https?://", word):
        host = urlsplit(word).hostname
        parts = [host] if re.fullmatch(r"[\d.:]+|[^.]+", host) else host.split(".")[-2::-1]
    else:
        word = re.sub(r"(?<=.)(?:@|:|==)[\w.*^~-]+$|\.\w{1,4}$", "", word)
        parts = re.split(r"[\\/.]", word.lstrip("@"))[::-1]
    for part in parts:
        core = re.sub(r"(?:^|(?<=[-_]))(?:mcp|server)(?=[-_]|$)[-_]?", "", part).strip("-_.")
        if core and core not in _DULL:
            return core
    return ""
