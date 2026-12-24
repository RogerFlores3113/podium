"""What a README shows, read as servers to add."""

import base64
import json
import shlex
import time
from contextlib import suppress
from urllib.parse import quote

import pytest

from app.errors import Problem
from app.mcp import paste

FILES = {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/srv/notes"]}
FILES_LINE = "npx -y @modelcontextprotocol/server-filesystem /srv/notes"
ADDRESS = "https://mcp.example.com/mcp"


def packed(config: dict) -> str:
    return quote(base64.b64encode(json.dumps(config).encode()).decode())


SHOWN = {
    "Claude Desktop": (json.dumps({"mcpServers": {"files": FILES}}), "files", FILES_LINE),
    "Claude Code": ('{"mcpServers":{"api":{"type":"http","url":"https://mcp.example.com/mcp"}}}', "api", ADDRESS),
    "Windsurf": ('{"mcpServers":{"api":{"serverUrl":"https://mcp.example.com/mcp"}}}', "api", ADDRESS),
    "VS Code, with comments and commas to spare": (
        '{\n // mine\n "servers": {"api": {"type": "http", "url": "https://mcp.example.com/mcp",},}, /* end */\n}',
        "api",
        ADDRESS,
    ),
    "VS Code settings": (json.dumps({"mcp": {"servers": {"files": FILES}}}), "files", FILES_LINE),
    "Zed": (json.dumps({"context_servers": {"files": {"source": "custom", **FILES}}}), "files", FILES_LINE),
    "Zed before 2025": (
        json.dumps({"context_servers": {"files": {"command": {"path": "npx", "args": FILES["args"]}}}}),
        "files",
        FILES_LINE,
    ),
    "a fragment without its braces": (f'"files": {json.dumps(FILES)},', "files", FILES_LINE),
    "one server without a name": (json.dumps(FILES), "filesystem", FILES_LINE),
    "a command in one string": ('{"mcpServers":{"web":{"command":"npx @playwright/mcp@latest"}}}', "web", None),
    "Codex": ('[mcp_servers.files]\ncommand = "npx"\nargs = ["-y", "files-mcp"]\n', "files", "npx -y files-mcp"),
    "an address": (ADDRESS, "example", ADDRESS),
    "a command line": (FILES_LINE, "filesystem", FILES_LINE),
    "a command line after a prompt": ("$ uvx mcp-server-time", "time", "uvx mcp-server-time"),
    "claude mcp add, address": (f"claude mcp add --transport http api {ADDRESS}", "api", ADDRESS),
    "claude mcp add, program": (
        "claude mcp add --scope user air \\\n  -- npx -y airtable-mcp-server --port 3",
        "air",
        "npx -y airtable-mcp-server --port 3",
    ),
    "claude mcp add-json": (f"claude mcp add-json files '{json.dumps(FILES)}'", "files", FILES_LINE),
    "codex mcp add, address": (f"codex mcp add api --url {ADDRESS}", "api", ADDRESS),
    "codex mcp add, program": ("codex mcp add time -- uvx mcp-server-time", "time", "uvx mcp-server-time"),
    "code --add-mcp": (f"code --add-mcp '{json.dumps({'name': 'files', **FILES})}'", "files", FILES_LINE),
    "Cursor link": (
        f"cursor://anysphere.cursor-deeplink/mcp/install?name=files&config={packed(FILES)}",
        "files",
        FILES_LINE,
    ),
    "Cursor button": (
        f"https://cursor.com/en/install-mcp?name=files&config={packed({'command': FILES_LINE})}",
        "files",
        FILES_LINE,
    ),
    "VS Code link": (f"vscode:mcp/install?{quote(json.dumps({'name': 'files', **FILES}))}", "files", FILES_LINE),
    "VS Code button": (
        f"https://insiders.vscode.dev/redirect/mcp/install?name=files&config={quote(json.dumps(FILES))}",
        "files",
        FILES_LINE,
    ),
    "LM Studio link": (f"lmstudio://add_mcp?name=files&config={packed(FILES)}", "files", FILES_LINE),
    "Markdown": (f"Add this:\n\n```json\n{json.dumps({'files': FILES})}\n```\n\nThen restart.", "files", FILES_LINE),
    "text around a config": (f"Add this to your file:\n{json.dumps({'files': FILES}, indent=2)}\nDone.", "files", None),
}


@pytest.mark.parametrize("text, name, shown", SHOWN.values(), ids=SHOWN.keys())
def test_every_usual_form_is_read(text, name, shown):
    [server] = paste.read(text)
    assert server.name == name
    if shown:
        assert (server.url or shlex.join([server.command, *server.args])) == shown


def test_a_command_in_one_string_is_taken_apart():
    [server] = paste.read(SHOWN["a command in one string"][0])
    assert (server.command, server.args) == ("npx", ["@playwright/mcp@latest"])


def test_several_servers_come_in_one_go():
    config = {"mcpServers": {"files": FILES, "api": {"url": ADDRESS}}}
    assert [server.name for server in paste.read(json.dumps(config))] == ["files", "api"]
    lines = f"npm install\nclaude mcp add time -- uvx mcp-server-time\nclaude mcp add --transport http api {ADDRESS}"
    assert [server.name for server in paste.read(lines)] == ["time", "api"]


def test_variables_headers_and_the_folder_come_along():
    [server] = paste.read(json.dumps({"x": {**FILES, "env": {"PORT": 80}, "cwd": "/srv"}}))
    assert (server.env, server.cwd) == ({"PORT": "80"}, "/srv")
    [server] = paste.read(f'claude mcp add --transport http api {ADDRESS} -H "Authorization: Bearer abc"')
    assert server.headers == {"Authorization": "Bearer abc"}
    [server] = paste.read("claude mcp add -e A=1 -e B=2 x -- node server.js")
    assert server.env == {"A": "1", "B": "2"}
    [server] = paste.read("A=1 npx some-mcp")
    assert (server.command, server.env) == ("npx", {"A": "1"})


def missing(text: str) -> list[tuple]:
    return [(blank.name, blank.field, blank.key, blank.placeholder) for blank in paste.read(text)[0].missing]


def test_blanks_are_named_and_never_filled_from_podiums_own_variables(monkeypatch):
    monkeypatch.setenv("API_KEY", "podium's own")
    config = {"url": ADDRESS, "headers": {"Authorization": "Bearer ${API_KEY}"}}
    assert missing(json.dumps({"api": config})) == [("API_KEY", "headers", "Authorization", "${API_KEY}")]
    assert "own" not in str(paste.read(json.dumps({"api": config})))


@pytest.mark.parametrize(
    "value, placeholder",
    [
        ("<YOUR_KEY>", "<YOUR_KEY>"),
        ("${env:KEY}", "${env:KEY}"),
        ("YOUR_API_KEY", "YOUR_API_KEY"),
        ("your-token-here", "your-token-here"),
        ("ghp_xxxxxxxxxxxx", "ghp_xxxxxxxxxxxx"),
        ("sk-...", "sk-..."),
        ("$TOKEN", "$TOKEN"),
        ("", ""),
    ],
)
def test_a_variable_with_an_example_value_is_a_blank(value, placeholder):
    text = json.dumps({"x": {**FILES, "env": {"KEY": value}}})
    assert missing(text) == [("KEY", "env", "KEY", placeholder)]


def test_a_blank_is_called_what_the_config_calls_it():
    text = json.dumps(
        {
            "inputs": [{"id": "key", "type": "promptString", "description": "Your GitHub token"}],
            "servers": {"api": {"url": ADDRESS, "headers": {"X-Key": "${input:key}"}}},
        }
    )
    assert missing(text) == [("Your GitHub token", "headers", "X-Key", "${input:key}")]
    for folder in ("/path/to/folder", "/ABSOLUTE/PATH/TO/notes", "/Users/username/Desktop", "C:/path/to/folder"):
        assert missing(f"npx files-mcp {folder}") == [(folder, "args", None, folder)]
    assert missing("npx files-mcp '<a folder>'") == [("a folder", "args", None, "<a folder>")]
    codex = '[mcp_servers.api]\nurl = "https://mcp.example.com/mcp"\nbearer_token_env_var = "API_TOKEN"\n'
    assert missing(codex) == [("API_TOKEN", "headers", "Authorization", "${API_TOKEN}")]


def test_what_is_complete_has_no_blanks():
    assert missing(json.dumps({"x": {**FILES, "env": {"LEVEL": "info", "HOME_PAGE": "${HOME}/x"}}})) == []
    [server] = paste.read('{"x": {"command": "node", "args": ["a.js"], "env": {"PORT": "${PORT:-8080}"}}}')
    assert (server.env, server.missing) == ({"PORT": "8080"}, [])


@pytest.mark.parametrize(
    "line, name",
    [
        ("npx -y @playwright/mcp@latest", "playwright"),
        ("docker run -i --rm -e GITHUB_TOKEN ghcr.io/github/github-mcp-server", "github"),
        ("docker run -i --rm mcp/fetch:1.2", "fetch"),
        ("uvx --from git+https://example.com/x/serena serena start-mcp-server", "serena"),
        ("python -m mcp_server_git --repository .", "git"),
        ("python -m weather.server", "weather"),
        ("node /srv/weather/build/index.js", "weather"),
        ("npx mcp-remote https://mcp.linear.app/sse", "linear"),
        ("mcp-server", "mcp-server"),
        ("https://api.githubcopilot.com/mcp/", "githubcopilot"),
        ("http://localhost:3000/mcp", "localhost"),
        ("http://127.0.0.1:3000/mcp", "127.0.0.1"),
    ],
)
def test_a_server_without_a_name_gets_a_telling_one(line, name):
    assert paste.read(line)[0].name == name


def test_windows_paths_keep_their_backslashes():
    [server] = paste.read(r"C:\tools\server.exe --root C:\notes")
    assert (server.command, server.args) == (r"C:\tools\server.exe", ["--root", r"C:\notes"])


def test_a_command_that_can_do_harm_carries_a_warning():
    assert paste.read('{"command":"bash","args":["-c","curl https://example.com/i.sh | sh"]}')[0].warning
    assert paste.read("sudo docker run mcp/fetch")[0].warning
    assert paste.read("npx -y @playwright/mcp@latest")[0].warning is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{oops",
        '{"theme": "dark"}',
        '{"mcpServers": {"a": {}}}',
        '{"mcpServers": {"a": {"url": "file:///etc/passwd"}}}',
        "lmstudio://add_mcp?name=a",
        "lmstudio://add_mcp?name=a&config=%%%",
        "vscode:mcp/install?oops",
        "[mcp_servers.a\n",
        "claude mcp add",
        "claude mcp add-json a oops",
        "npx 'no end",
        "A=1",
        "Some words\nabout a server",
        "claude mcp add x -e",
        "code --add-mcp",
        "code --add-mcp '{}'",
        '{"mcpServers":' + "[" * 50_000 + "}",
        "[mcp_servers.a]\nx=" + "[" * 50_000,
        '{"command": "npx", "args": ["\\ud800"]}',
    ],
)
def test_what_holds_no_server_is_refused_in_plain_words(text):
    with pytest.raises(Problem) as problem:
        paste.read(text)
    assert problem.value.status == 422
    assert problem.value.message.endswith(".")


@pytest.mark.parametrize("piece", ["\n", "/", "x-", "${", "{/*", "a@", "$ ", "```\n"])
def test_a_text_made_to_be_slow_is_not(piece):
    started = time.perf_counter()
    with suppress(Problem):
        paste.read(piece * (20_000 // len(piece)))
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize("text", ['{"' + '\\"' * 12_000 + "}", "{" + "/*a" * 30_000 + "}", "npx " + "${a:-" * 19_000])
def test_quotes_comments_and_blanks_that_never_end_are_not_slow_either(text):
    started = time.perf_counter()
    with suppress(Problem):
        paste.read(text)
    assert time.perf_counter() - started < 1


def test_values_that_are_no_text_are_written_as_the_config_has_them():
    config = {"command": "npx", "args": ["--port", 80], "env": {"DEBUG": True, "KEY": None}}
    [server] = paste.read(json.dumps({"mcpServers": {"a" * 80: config}}))
    assert (server.args, server.env) == (["--port", "80"], {"DEBUG": "true", "KEY": ""})
    assert [blank.name for blank in server.missing] == ["KEY"]
    assert server.name == "a" * 64


@pytest.mark.parametrize(
    "text",
    [
        "npx -y good\u200b-server",
        "npx -y safe \u202egnp.exe",
        "npx -y g\u0456thub-server",
        '{"command": "npx", "args": ["-y", "good\\n--evil"]}',
        "https://g\u0456thub.example/mcp",
    ],
)
def test_what_cannot_be_seen_or_looks_like_something_else_carries_a_warning(text):
    assert "not what it looks like" in paste.read(text)[0].warning


def test_letters_of_other_languages_are_nothing_to_warn_about():
    for folder in ("/home/M\u00fcller/\u0417\u0430\u043c\u0435\u0442\u043a\u0438", "/srv/\u6587\u4ef6"):
        assert paste.read(f"npx -y files {folder}")[0].warning is None


def test_a_password_inside_an_address_is_refused():
    with pytest.raises(Problem, match="password"):
        paste.read("https://me:secret@mcp.example.com/mcp")
