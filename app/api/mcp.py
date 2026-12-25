"""Tool servers Podium connects to: adding them, what each of their tools may do, and signing in to them."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.api.deps import App, Me
from app.mcp import paste, tools
from app.mcp.hub import Hub, fingerprint
from app.mcp.tools import Rule
from app.models import McpServer

router = APIRouter(prefix="/mcp", tags=["mcp"])

NO_ZERO = r"^[^\x00]*$"  # neither a program nor Postgres takes the character zero
Text = Annotated[str, StringConstraints(pattern=NO_ZERO, max_length=10_000)]
Line = Annotated[str, StringConstraints(pattern=NO_ZERO, strip_whitespace=True)]
Name = Annotated[Line, Field(min_length=1, max_length=64)]
Place = Annotated[Line, Field(max_length=1_000)]
Address = Annotated[Line, Field(max_length=2_000)]
Args = Annotated[list[Text], Field(max_length=200)]


class ServerTool(BaseModel):
    name: str
    title: str
    description: str
    rule: Rule
    changed: bool  # it was always allowed, and asks again because the server changed it
    read_only: bool  # according to the server


class ServerOut(BaseModel):
    """What a server offered last time stands in while it is not ready."""

    id: uuid.UUID
    name: str
    title: str | None  # what it calls itself
    command: str | None
    args: list[str]
    cwd: str | None
    env_names: list[str]
    to_confirm: str  # stands for the command, arguments, folder and names of variables as they are here
    url: str | None
    header_names: list[str]
    enabled: bool
    state: Literal["off", "starting", "ready", "needs_ok", "sign_in", "failed"]
    message: str | None  # why it is in this state, and what to do
    tools: list[ServerTool]
    protocol: str | None
    version: str | None
    signed_in: bool


class PastedText(BaseModel):
    text: str = Field(max_length=100_000)


class BlankOut(BaseModel):
    """A value that only the person knows."""

    model_config = ConfigDict(from_attributes=True)

    name: str  # what to ask for
    field: Literal["args", "env", "headers", "url", "cwd"]
    key: str | None  # the variable or header
    placeholder: str  # the text to replace there. Empty when the whole value is missing.


class FoundServer(BaseModel):
    """A server in the text, with everything that has to be sent to add it. Nothing is saved yet."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    command: str | None
    args: list[str]
    cwd: str | None
    env: dict[str, str]
    url: str | None
    headers: dict[str, str]
    missing: list[BlankOut]
    warning: str | None  # why to look twice before adding it


class NewServer(BaseModel):
    """A command or an address."""

    name: Name
    command: Place | None = None
    args: Args = []
    cwd: Place | None = None
    env: dict[Text, Text] = Field({}, max_length=100)
    url: Address | None = None
    headers: dict[Text, Text] = Field({}, max_length=100)
    confirmed: bool = False  # the person saw exactly this command and agreed to it


class ServerChanges(BaseModel):
    """Only the fields that are sent are changed. A command that changed has to be confirmed again.

    `confirmed` is the `to_confirm` of the server the person was looking at when they agreed to the command,
    with the changes sent here. If it changed since then in another window, nothing is saved.
    """

    name: Name | None = None
    enabled: bool | None = None
    command: Place | None = None
    args: Args | None = None
    cwd: Place | None = None
    env: dict[Text, Text | None] | None = Field(None, max_length=100)  # null takes a variable away, or all of them
    url: Address | None = None
    headers: dict[Text, Text | None] | None = Field(None, max_length=100)  # like env
    rules: dict[str, Rule] | None = None  # by the name of the tool
    confirmed: str | None = None


class LogOut(BaseModel):
    lines: list[str]  # the last ones, with the values of variables and headers hidden


class SignInStart(BaseModel):
    """Empty, unless the service has to know Podium first. Then this is what it gave the person."""

    client_id: Annotated[Text, Field(min_length=1)] | None = None
    client_secret: Text | None = None


class SignInPage(BaseModel):
    url: str  # where the person signs in


class SignInAnswer(BaseModel):
    address: str = Field(max_length=10_000)  # the whole one the browser came back to


@router.get("/servers")
async def list_all(app: App, me: Me) -> list[ServerOut]:
    return [_out(app.mcp, server) for server in await app.mcp.servers(me.user_id)]


@router.post("/servers/read")
async def read(body: PastedText, me: Me) -> list[FoundServer]:
    """Finds the servers in whatever a README shows. Nothing is saved, started or opened."""
    return paste.read(body.text)


@router.post("/servers", status_code=201)
async def add(body: NewServer, app: App, me: Me) -> ServerOut:
    """Does not wait for the server. Without `confirmed` a program is saved, but not started."""
    return _out(app.mcp, await app.mcp.add(me, _sent(body), body.confirmed))


@router.patch("/servers/{server_id}")
async def change(server_id: uuid.UUID, body: ServerChanges, app: App, me: Me) -> ServerOut:
    return _out(app.mcp, await app.mcp.change(me.user_id, server_id, _sent(body), body.confirmed))


@router.delete("/servers/{server_id}", status_code=204)
async def remove(server_id: uuid.UUID, app: App, me: Me) -> None:
    await app.mcp.remove(me.user_id, server_id)


@router.post("/servers/{server_id}/restart")
async def restart(server_id: uuid.UUID, app: App, me: Me) -> ServerOut:
    return _out(app.mcp, await app.mcp.restart(me.user_id, server_id))


@router.get("/servers/{server_id}/log")
async def log(server_id: uuid.UUID, app: App, me: Me) -> LogOut:
    server = await app.mcp.server(me.user_id, server_id)
    return LogOut(lines=app.mcp.look(server).log)


@router.post("/servers/{server_id}/sign-in")
async def begin_sign_in(server_id: uuid.UUID, body: SignInStart, request: Request, app: App, me: Me) -> SignInPage:
    """The service sends the browser back to /sign-in/finish of the interface this request came from."""
    origin = request.headers.get("origin") or str(request.base_url).rstrip("/")  # checked by the guard
    client = (body.client_id, body.client_secret) if body.client_id else None
    return SignInPage(url=await app.mcp.begin_sign_in(me.user_id, server_id, origin, client))


@router.post("/sign-in/finish")
async def finish_sign_in(body: SignInAnswer, app: App, me: Me) -> ServerOut:
    return _out(app.mcp, await app.mcp.finish_sign_in(me.user_id, body.address))


@router.post("/servers/{server_id}/sign-out")
async def sign_out(server_id: uuid.UUID, app: App, me: Me) -> ServerOut:
    return _out(app.mcp, await app.mcp.sign_out(me.user_id, server_id))


def _sent(body: NewServer | ServerChanges) -> dict:
    """An empty command, folder or address is none. Null only means something where a value can be taken away."""
    sent = body.model_dump(exclude_unset=True, exclude={"confirmed"})
    sent |= {name: sent[name] or None for name in ("command", "cwd", "url") if name in sent}
    return {name: value for name, value in sent.items() if value is not None or name not in ("name", "enabled", "args")}


def _out(hub: Hub, server: McpServer) -> ServerOut:
    look = hub.look(server)
    return ServerOut(
        id=server.id,
        name=server.name,
        title=look.title,
        command=server.command,
        args=server.args,
        cwd=server.cwd,
        env_names=server.options.get("env_names", []),
        to_confirm=fingerprint(server),
        url=server.url,
        header_names=server.options.get("header_names", []),
        enabled=server.enabled,
        state=look.state,
        message=look.message,
        tools=[_tool_out(server.rules, tool) for tool in look.tools],
        protocol=look.protocol,
        version=look.version,
        signed_in=bool(server.options.get("signed_in")) and look.state != "sign_in",
    )


def _tool_out(rules: dict, tool: dict) -> ServerTool:
    rule, changed = tools.rule_of(rules, tool)
    return ServerTool(
        name=tool["name"],
        title=tool["title"],
        description=tool["description"],
        rule=rule,
        changed=changed,
        read_only=tool["read_only"],
    )
