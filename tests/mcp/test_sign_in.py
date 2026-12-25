"""Signing in to tool servers, with a real service on this computer that hands out tokens."""

import asyncio
import json
import socket
from contextlib import asynccontextmanager
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from mcp.client.oauth import AuthorizationRequiredError, OAuthUnavailableError
from mcp.shared.auth import OAuthClientInformationFull
from sqlalchemy import select
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.routing import Route

from app.auth import Identity
from app.config import settings
from app.errors import Problem
from app.mcp.sign_in import Store
from app.models import SignIn
from app.services import encryption
from app.tools.base import ToolFailed
from tests.mcp.servers.club import Desk, build
from tests.mcp.servers.helpers import serving, until

PODIUM = "http://127.0.0.1:7635"


@asynccontextmanager
async def club(takes_new_apps=True):
    """The address of the club, and the desk where people sign in."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    desk = Desk()
    async with serving(build(f"http://127.0.0.1:{port}", desk, takes_new_apps).streamable_http_app(), port) as address:
        yield f"{address}/mcp", desk


@pytest.fixture
async def visit(runtime):
    """A club, and a server in Podium that leads to it. Afterwards nobody is connected."""

    @asynccontextmanager
    async def visit(**options):
        async with club(**options) as (url, desk):
            server = await runtime.mcp.add(Identity("local"), {"name": "Club", "url": url}, False)
            await until(lambda: runtime.mcp.look(server).state == "sign_in")
            yield server, desk
            await runtime.mcp.close()

    return visit


async def browse(url: str) -> str:
    """What a browser does with the address: it comes back to Podium with a code."""
    async with httpx2.AsyncClient(trust_env=False) as browser:
        return (await browser.get(url)).headers["location"]


async def sign_in(runtime, server):
    url = await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)
    server = await runtime.mcp.finish_sign_in("local", await browse(url))
    await until(lambda: runtime.mcp.look(server).state == "ready")
    return server


async def who(runtime, server) -> str:
    entry = runtime.mcp.look(server).tools[0]
    result = await runtime.mcp.call("local", server.id, entry, {}, lambda line: None)
    return result["content"][0]["text"]


async def kept(runtime) -> list[SignIn]:
    async with runtime.db.read() as session:
        return list(await session.scalars(select(SignIn).order_by(SignIn.key)))


# ---- the whole way ----


async def test_a_sign_in_opens_the_server(runtime, visit):
    async with visit() as (server, desk):
        look = runtime.mcp.look(server)
        assert look.message == "Sign in to use this server. If you have a key for it, add it as a header instead."
        url = await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)
        back = await browse(url)
        assert back.startswith(f"{PODIUM}/sign-in/finish/")
        server = await runtime.mcp.finish_sign_in("local", back)
        assert server.options["signed_in"] is True
        await until(lambda: runtime.mcp.look(server).state == "ready")
        assert await who(runtime, server) == "Ada"
        [token] = desk.access
        assert not any(token.encode() in row.cipher for row in await kept(runtime))
        assert (await runtime.mcp.finish_sign_in("local", back)).id == server.id  # the page was reloaded
        assert await who(runtime, server) == "Ada"


async def test_only_the_person_who_began_a_sign_in_can_finish_it(runtime, visit):
    async with visit() as (server, desk):
        back = await browse(await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None))
        with pytest.raises(Problem, match="This sign-in can no longer be finished. Begin again") as caught:
            await runtime.mcp.finish_sign_in("ada", back)
        assert (caught.value.status, desk.access) == (409, {})
        await runtime.mcp.finish_sign_in("local", back)
        await until(lambda: runtime.mcp.look(server).state == "ready")


async def test_an_answer_that_nobody_asked_for_is_refused(runtime, visit):
    async with visit() as (server, _):
        for back in (f"{PODIUM}/sign-in/finish/x?code=1&state=2", f"{PODIUM}/sign-in/finish/x", "nonsense", ""):
            with pytest.raises(Problem, match="This sign-in can no longer be finished"):
                await runtime.mcp.finish_sign_in("local", back)
        assert runtime.mcp.look(server).state == "sign_in"


async def test_a_declined_sign_in_changes_nothing(runtime, visit):
    async with visit() as (server, _):
        url = await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)
        asked = {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}
        back = f"{asked['redirect_uri']}?error=access_denied&state={asked['state']}"
        with pytest.raises(Problem, match="The sign-in was declined, so nothing changed."):
            await runtime.mcp.finish_sign_in("local", back)
        assert runtime.mcp.look(server).state == "sign_in"


async def test_a_token_is_renewed_without_the_person(runtime, visit):
    async with visit() as (server, desk):
        server = await sign_in(runtime, server)
        desk.access.clear()
        assert await who(runtime, server) == "Ada"
        assert desk.renewed == 1


async def test_when_nothing_can_be_renewed_the_person_is_asked_again(runtime, visit):
    async with visit() as (server, desk):
        server = await sign_in(runtime, server)
        desk.access.clear()
        desk.refresh.clear()
        with pytest.raises(ToolFailed, match="Club wants the person to sign in again, in the settings."):
            await who(runtime, server)
        await until(lambda: runtime.mcp.look(server).state == "sign_in")
        server = await sign_in(runtime, server)
        assert await who(runtime, server) == "Ada"


async def test_signing_out_forgets_the_tokens_here_and_there(runtime, visit):
    async with visit() as (server, desk):
        server = await sign_in(runtime, server)
        server = await runtime.mcp.sign_out("local", server.id)
        assert server.options["signed_in"] is False
        assert desk.access == {}
        assert not [row.key for row in await kept(runtime) if "/tokens/" in row.key]
        await until(lambda: runtime.mcp.look(server).state == "sign_in")


async def test_removing_a_server_forgets_its_sign_in(runtime, visit):
    async with visit() as (server, desk):
        await sign_in(runtime, server)
        await runtime.mcp.remove("local", server.id)
        await until(lambda: desk.access == {})
        assert not [row.key for row in await kept(runtime) if "/tokens/" in row.key]


async def test_a_sign_in_does_not_count_for_an_address_that_was_changed_meanwhile(runtime, visit):
    async with visit() as (server, desk):
        back = await browse(await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None))
        await runtime.mcp.change("local", server.id, {"url": "http://127.0.0.1:9/mcp"}, None)
        with pytest.raises(Problem, match="The address of this server changed. Begin again"):
            await runtime.mcp.finish_sign_in("local", back)
        assert not (await runtime.mcp.server("local", server.id)).options.get("signed_in")
        assert (desk.access, await kept_for(runtime, server)) == ({}, [])


async def test_a_sign_in_for_a_server_that_was_removed_meanwhile_leaves_no_tokens(runtime, visit):
    async with visit() as (server, desk):
        back = await browse(await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None))
        await runtime.mcp.remove("local", server.id)
        with pytest.raises(Problem, match="This tool server does not exist"):
            await runtime.mcp.finish_sign_in("local", back)
        assert (desk.access, await kept_for(runtime, server)) == ({}, [])


async def test_a_service_that_has_to_know_podium_first_gets_what_the_person_registered(runtime, visit):
    async with visit(takes_new_apps=False) as (server, desk):
        with pytest.raises(Problem, match="Register an app there, and enter its client ID here") as caught:
            await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)
        assert caught.value.kind == "client_needed"
        redirect = caught.value.extra["redirect_uri"]
        assert redirect.startswith(f"{PODIUM}/sign-in/finish/")
        about = {"redirect_uris": [redirect], "token_endpoint_auth_method": "client_secret_post"}
        await desk.register_client(OAuthClientInformationFull(client_id="mine", client_secret="hush", **about))
        url = await runtime.mcp.begin_sign_in("local", server.id, PODIUM, ("mine", "wrong"))
        with pytest.raises(Problem, match="did not accept the client ID or its secret"):
            await runtime.mcp.finish_sign_in("local", await browse(url))
        url = await runtime.mcp.begin_sign_in("local", server.id, PODIUM, ("mine", "hush"))
        await runtime.mcp.finish_sign_in("local", await browse(url))
        await until(lambda: runtime.mcp.look(server).state == "ready")
        assert not any(b"hush" in row.cipher for row in await kept(runtime))
        await runtime.mcp.remove("local", server.id)
        async with asyncio.timeout(5):
            while await kept_for(runtime, server):
                await asyncio.sleep(0.01)


async def kept_for(runtime, server) -> list[str]:
    return [row.key for row in await kept(runtime) if str(server.id) in row.key or "/tokens/" in row.key]


async def test_a_server_without_a_sign_in_says_that_it_needs_a_key(runtime):
    refusing = Starlette(routes=[Route("/mcp", lambda _: Response(status_code=401), methods=["GET", "POST"])])
    async with serving(refusing) as address:
        wanted = {"name": "Shop", "url": f"{address}/mcp", "headers": {"X-Key": "wrong"}}
        server = await runtime.mcp.add(Identity("local"), wanted, False)
        await until(lambda: runtime.mcp.look(server).state == "sign_in")
        message = "The server did not accept the value of X-Key. Correct it, or sign in."
        assert runtime.mcp.look(server).message == message
        with pytest.raises(Problem, match="offers no sign-in that Podium can use. If you have a key"):
            await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)
        await runtime.mcp.close()


async def test_there_is_nothing_to_sign_in_to_for_programs_and_keys(runtime):
    program = await runtime.mcp.add(Identity("local"), {"name": "Program", "command": "npx"}, False)
    with pytest.raises(Problem, match="This server is a program, so there is nothing to sign in to."):
        await runtime.mcp.begin_sign_in("local", program.id, PODIUM, None)
    keyed = {"name": "Key", "url": "http://127.0.0.1:9/mcp", "headers": {"authorization": "Bearer abc"}}
    server = await runtime.mcp.add(Identity("local"), keyed, False)
    with pytest.raises(Problem, match="gets a key in its Authorization header. Remove the header"):
        await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)


async def test_podium_can_show_a_document_about_itself_instead_of_registering(runtime, visit, monkeypatch):
    monkeypatch.setenv("PODIUM_CLIENT_ID_URL", "https://podium.example/client.json")
    known = {"client_id_metadata_document_supported": True, "authorization_response_iss_parameter_supported": True}
    from mcp.server.auth import routes

    build_metadata = routes.build_metadata
    monkeypatch.setattr(routes, "build_metadata", lambda *a, **b: build_metadata(*a, **b).model_copy(update=known))
    async with visit() as (server, desk):
        url = await runtime.mcp.begin_sign_in("local", server.id, PODIUM, None)
        asked = parse_qs(urlsplit(url).query)
        assert asked["client_id"] == ["https://podium.example/client.json"]
        assert asked["redirect_uri"] == [f"{PODIUM}/sign-in/finish/cimd"]
        assert desk.clients == {}


# ---- sign-ins that fail during a call ----


async def test_a_tool_that_needs_more_access_does_not_stop_the_others(runtime, visit, monkeypatch):
    async with visit() as (server, _):
        server = await sign_in(runtime, server)
        connection = runtime.mcp._connections["local", server.id]
        error = AuthorizationRequiredError(reason="insufficient_scope")

        async def refuse(*_, **__):
            raise error

        with monkeypatch.context() as patch:
            patch.setattr(connection._client, "call_tool", refuse)
            with pytest.raises(ToolFailed, match="wants the person to sign in again"):
                await who(runtime, server)
        look = runtime.mcp.look(server)
        assert (look.state, look.message) == (
            "ready",
            "One of the tools needs more access than you gave. Sign in again to use it.",
        )
        assert await who(runtime, server) == "Ada"

        error = OAuthUnavailableError()
        with monkeypatch.context() as patch:
            patch.setattr(connection._client, "call_tool", refuse)
            with pytest.raises(ToolFailed, match="does not answer, so the call did not run. Try again later."):
                await who(runtime, server)


# ---- what is remembered ----


async def test_only_who_knows_the_latest_value_can_replace_it(db):
    store = Store(db)
    assert await store.get("tokens") is None
    assert await store.compare_and_set("tokens", "guess", "new", None) is False
    assert await store.compare_and_set("tokens", None, "first", None) is True
    assert await store.compare_and_set("tokens", None, "second", None) is False
    assert await store.compare_and_set("tokens", "first", "second", None) is True
    assert await store.get("tokens") == "second"
    assert await store.compare_and_set("tokens", "first", None, None) is False
    assert await store.compare_and_set("tokens", "second", None, None) is True
    assert await store.get("tokens") is None


async def test_of_two_who_write_at_once_one_wins(db):
    store = Store(db)
    assert sorted(await asyncio.gather(*(store.compare_and_set("a", None, str(n), None) for n in range(4)))) == [
        False,
        False,
        False,
        True,
    ]
    latest = await store.get("a")
    results = await asyncio.gather(*(store.compare_and_set("a", latest, f"new {n}", None) for n in range(4)))
    assert results.count(True) == 1


async def test_a_value_is_gone_when_its_time_has_come(db):
    store = Store(db)
    await store.compare_and_set("state", None, "old", 0)
    assert await store.get("state") is None
    assert await store.compare_and_set("state", None, "new", 60) is True
    assert await store.get("state") == "new"


async def test_a_value_that_can_no_longer_be_read_counts_as_none(db):
    async with db.write() as session:
        session.add(SignIn(key="tokens", cipher=b"v1:nonsense"))
    store = Store(db)
    assert await store.get("tokens") is None
    assert await store.compare_and_set("tokens", None, "new", None) is True
    assert await store.get("tokens") == "new"


async def test_a_token_can_be_longer_than_what_kms_encrypts(db, monkeypatch):
    def lock(KeyId, Plaintext):
        assert len(Plaintext) <= 4096
        return {"CiphertextBlob": b"kms:" + Plaintext[::-1]}

    kms = SimpleNamespace(encrypt=lock, decrypt=lambda CiphertextBlob: {"Plaintext": CiphertextBlob[4:][::-1]})
    monkeypatch.setattr(settings, "kms_key_id", "a-key")
    monkeypatch.setattr(encryption, "_kms", lambda: kms)
    store, value = Store(db), json.dumps({"access_token": "long " * 10_000})
    assert await store.compare_and_set("tokens", None, value, None) is True
    assert await store.get("tokens") == value
