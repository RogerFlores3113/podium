"""Letting other apps use Podium: what they may do, their tokens, and what to copy into each of them."""

import json
import os
import shlex
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from app import paths
from app.api.deps import App, Me
from app.config import settings
from app.errors import Problem, invalid
from app.mcp import tokens
from app.mcp.server import OFFERS, switched_on
from app.services import user_settings

PLACEHOLDER = "YOUR_TOKEN"
SAME_VALUE = "THE_VALUE_PODIUM_WAS_STARTED_WITH"
BRIDGE = "mcp-remote@0.19.1"  # one version and never the newest by itself: the person's token passes through it

APPS = {
    "claude-desktop": "Claude Desktop",
    "claude-code": "Claude Code",
    "codex": "Codex",
    "cursor": "Cursor",
    "lm-studio": "LM Studio",
    "vs-code": "VS Code",
    "other": "Other apps",
}
NEXT_TO_OTHERS = "If the file lists other servers already, add podium next to them."
IN_CLAUDE_DESKTOP = (
    f"In Claude Desktop open Settings, Developer, Edit Config, and put this into the file. {NEXT_TO_OTHERS} "
    "Then quit Claude Desktop completely and start it again."
)
IN_CURSOR = f"Put this into the file .cursor/mcp.json in your home folder. {NEXT_TO_OTHERS}"
IN_LM_STUDIO = (
    f"In LM Studio open the Program tab, Install, Edit mcp.json, and put this into the file. {NEXT_TO_OTHERS}"
)
IN_VS_CODE = f"Put this into the file .copilot/mcp-config.json in your home folder. {NEXT_TO_OTHERS}"
IN_OTHERS = "Many apps take tool servers in this form. Look for MCP in the settings of the app."
IN_TERMINAL = "Run this in a terminal."


def _no_guests(me: Me) -> None:
    if me.guest:
        raise Problem(403, "guests_cannot", "Guests cannot connect other apps. Sign in to an account first.")


router = APIRouter(tags=["share"], dependencies=[Depends(_no_guests)])


class SharedTool(BaseModel):
    name: str
    title: str
    about: str  # what another app can do with it
    enabled: bool


class Program(BaseModel):
    """What an app on this computer starts instead of calling the address. It needs no token."""

    command: str
    args: list[str]
    env: dict[str, str]  # only where Podium does not use its usual data. Secrets are named and not filled in.


class Way(BaseModel):
    """One way to connect an app: what to do, and the text to do it with."""

    kind: Literal["program", "address"]
    how: str
    text: str
    format: Literal["shell", "json"]


class OtherApp(BaseModel):
    id: str
    name: str
    ways: list[Way]  # the easier one first


class Sharing(BaseModel):
    enabled: bool  # the address. The program works either way, with the same tools.
    tools: list[SharedTool]
    address: str
    program: Program | None  # None on hosted Podium
    placeholder: str  # stands where the token belongs, in `text` and sometimes in `how`
    apps: list[OtherApp]


class SharingChanges(BaseModel):
    """Only the fields that are sent are changed."""

    enabled: bool | None = None
    tools: list[str] | None = None  # the names of all that are on


class TokenIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    hint: str  # its last characters
    created_at: datetime
    last_used_at: datetime | None


class NewToken(TokenOut):
    token: str  # only ever in this one answer


@router.get("/mcp/share")
async def get_sharing(request: Request, app: App, me: Me) -> Sharing:
    async with app.db.read() as session:
        share = (await user_settings.load(session, me.user_id)).share
    return _describe(request, share.on, switched_on(share.tools))


@router.patch("/mcp/share")
async def change_sharing(body: SharingChanges, request: Request, app: App, me: Me) -> Sharing:
    if unknown := set(body.tools or []) - {offer.name for offer in OFFERS}:
        raise invalid(f"Podium has nothing called {', '.join(sorted(unknown))} to share.")
    async with app.db.write() as session:
        share = (await user_settings.load(session, me.user_id)).share
        on = share.on if body.enabled is None else body.enabled
        tools = switched_on(share.tools if body.tools is None else body.tools)
        await user_settings.change(session, me.user_id, {"share": {"on": on, "tools": tools}})
    return _describe(request, on, tools)


@router.get("/tokens")
async def list_tokens(app: App, me: Me) -> list[TokenOut]:
    async with app.db.read() as session:
        return await tokens.list_tokens(session, me.user_id)


@router.post("/tokens")
async def create_token(body: TokenIn, app: App, me: Me) -> NewToken:
    async with app.db.write() as session:
        row, token = await tokens.create(session, me.user_id, body.name)
    return NewToken(**TokenOut.model_validate(row).model_dump(), token=token)


@router.delete("/tokens/{token_id}", status_code=204)
async def delete_token(token_id: uuid.UUID, app: App, me: Me) -> None:
    async with app.db.write() as session:
        await tokens.delete(session, me.user_id, token_id)


# ---- what to copy into other apps ----


def _describe(request: Request, enabled: bool, shared: list[str]) -> Sharing:
    base = request.base_url.replace(scheme="https") if settings.hosted else request.base_url
    address, program = f"{base}mcp", None if settings.hosted else _program()
    both = [_by_program(program), _by_address(address)] if program else [_by_address(address)]
    return Sharing(
        enabled=enabled,
        tools=[
            SharedTool(name=offer.name, title=offer.title, about=offer.about, enabled=offer.name in shared)
            for offer in OFFERS
        ],
        address=address,
        program=program,
        placeholder=PLACEHOLDER,
        apps=[OtherApp(id=id, name=name, ways=[ways[id] for ways in both]) for id, name in APPS.items()],
    )


def _program() -> Program:
    script = Path(sys.executable).with_name("podium.exe" if sys.platform == "win32" else "podium")
    # -P, or Python would look for our package in the folder the other app happens to be in.
    start = [str(script), "mcp"] if script.exists() else [sys.executable, "-P", "-m", "app.cli", "mcp"]
    return Program(command=start[0], args=start[1:], env=_environment())


def _environment() -> dict[str, str]:
    """Variables from the shell that decide which data Podium opens. Another app does not have them."""
    env = {"PODIUM_DATA_DIR": str(paths.data_dir().absolute())} if os.environ.get("PODIUM_DATA_DIR") else {}
    secret = ("PODIUM_DATABASE_URL", "PODIUM_SECRET_KEY")
    return env | {name: SAME_VALUE for name in secret if os.environ.get(name)}


def _by_program(program: Program) -> dict[str, Way]:
    entry = program.model_dump(exclude=None if program.env else {"env"})

    def file(how: str, entry: dict = entry) -> Way:
        return Way(kind="program", how=how, text=_config(entry), format="json")

    def line(add: str, option: str) -> Way:
        variables = [word for name, value in program.env.items() for word in (option, f"{name}={value}")]
        text = f"{add} {_quote([*variables, '--', program.command, *program.args])}"
        return Way(kind="program", how=IN_TERMINAL, text=text, format="shell")

    return {
        "claude-desktop": file(IN_CLAUDE_DESKTOP),
        "claude-code": line("claude mcp add --scope user podium", "-e"),
        "codex": line("codex mcp add podium", "--env"),
        "cursor": file(IN_CURSOR),
        "lm-studio": file(IN_LM_STUDIO),
        "vs-code": file(IN_VS_CODE, {"type": "stdio", "tools": ["*"]} | entry),
        "other": file(IN_OTHERS),
    }


def _by_address(address: str) -> dict[str, Way]:
    bearer = f"Bearer {PLACEHOLDER}"
    entry = {"url": address, "headers": {"Authorization": bearer}}
    bridge = {
        "command": "npx",
        # No space after the colon: Claude Desktop on Windows breaks arguments that contain one.
        "args": ["-y", BRIDGE, address, "--no-oauth", "--header", "Authorization:${PODIUM_AUTH}"],
        "env": {"PODIUM_AUTH": bearer},
    }
    codex = f"Codex reads the token from a variable. Set PODIUM_TOKEN to {PLACEHOLDER} where you start Codex. "

    def file(how: str, entry: dict) -> Way:
        return Way(kind="address", how=how, text=_config(entry), format="json")

    def line(how: str, text: str) -> Way:
        return Way(kind="address", how=how, text=text, format="shell")

    return {
        "claude-desktop": file(f"This way needs Node.js. {IN_CLAUDE_DESKTOP}", bridge),
        "claude-code": line(
            IN_TERMINAL,
            f'claude mcp add --scope user --transport http podium {address} --header "Authorization: {bearer}"',
        ),
        "codex": line(
            f"{codex}{IN_TERMINAL}", f"codex mcp add podium --url {address} --bearer-token-env-var PODIUM_TOKEN"
        ),
        "cursor": file(IN_CURSOR, entry),
        "lm-studio": file(IN_LM_STUDIO, entry),
        "vs-code": file(IN_VS_CODE, {"type": "http", "tools": ["*"]} | entry),
        "other": file(IN_OTHERS, {"type": "http"} | entry),
    }


def _config(entry: dict) -> str:
    return json.dumps({"mcpServers": {"podium": entry}}, indent=2, ensure_ascii=False)


def _quote(words: list[str]) -> str:
    return subprocess.list2cmdline(words) if sys.platform == "win32" else shlex.join(words)
