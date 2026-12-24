"""Keys for tools: whose key is used, and what of it is ever shown."""

import pytest
from sqlalchemy import select

from app.auth import Identity
from app.config import settings
from app.errors import Problem
from app.models import Secret
from app.services import keys

ME, OTHER = Identity("local"), Identity("someone-else")
KEY = "tvly-0123456789abcdef"


async def stored(runtime) -> list[Secret]:
    async with runtime.db.read() as session:
        return list(await session.scalars(select(Secret)))


async def available(runtime, me=ME) -> dict[str, keys.Key]:
    async with runtime.db.read() as session:
        return await keys.available(session, me)


async def test_a_key_is_encrypted_and_found_again(runtime):
    await keys.store(runtime, ME, "tavily", f"  {KEY}\n")
    (row,) = await stored(runtime)
    assert KEY.encode() not in row.cipher
    assert await keys.value_of(runtime, ME, "tavily") == KEY


async def test_a_new_key_replaces_the_old_one(runtime):
    await keys.store(runtime, ME, "brave", "the-first-key-of-all")
    await keys.store(runtime, ME, "brave", "the-second-key-of-all")
    assert await keys.value_of(runtime, ME, "brave") == "the-second-key-of-all"
    assert len(await stored(runtime)) == 1


async def test_nobody_gets_the_key_of_someone_else(runtime):
    await keys.store(runtime, OTHER, "tavily", KEY)
    assert await keys.value_of(runtime, ME, "tavily") == ""
    assert await available(runtime) == {}
    with pytest.raises(Problem) as problem:
        await keys.forget(runtime, ME, "tavily")
    assert problem.value.status == 404
    assert await keys.value_of(runtime, OTHER, "tavily") == KEY


async def test_a_key_from_the_environment_counts_until_there_is_an_own_one(runtime, monkeypatch):
    monkeypatch.setenv("EXA_API_KEY", "from-the-shell-1234")
    assert await keys.value_of(runtime, ME, "exa") == "from-the-shell-1234"
    assert await available(runtime) == {"exa": keys.Key("exa", "environment", "1234")}
    await keys.store(runtime, ME, "exa", "entered-by-hand-5678")
    assert await keys.value_of(runtime, ME, "exa") == "entered-by-hand-5678"
    assert await available(runtime) == {"exa": keys.Key("exa", "saved", "5678")}
    await keys.forget(runtime, ME, "exa")
    assert await keys.value_of(runtime, ME, "exa") == "from-the-shell-1234"


async def test_hosted_podium_lends_everybody_its_tavily_and_e2b_keys_only(runtime, monkeypatch):
    for name in ("TAVILY_API_KEY", "E2B_API_KEY", "BRAVE_API_KEY", "EXA_API_KEY"):
        monkeypatch.setenv(name, "key-of-the-server-1234")
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    guest = Identity("guest_1", guest=True)
    lent = await available(runtime, guest)
    assert set(lent) == {"tavily", "e2b"}
    assert {key.hint for key in lent.values()} == {""}, "the server's keys are nobody's business"
    assert await keys.value_of(runtime, guest, "tavily") == "key-of-the-server-1234"
    assert await keys.value_of(runtime, guest, "brave") == ""


async def test_guests_of_hosted_podium_bring_no_keys(runtime, monkeypatch):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    with pytest.raises(Problem) as problem:
        await keys.store(runtime, Identity("guest_1", guest=True), "tavily", KEY)
    assert problem.value.status == 403


async def test_a_key_whose_encryption_is_gone_has_to_be_entered_again(runtime):
    await keys.store(runtime, ME, "tavily", KEY)
    async with runtime.db.write() as session:
        (await session.scalar(select(Secret))).cipher = b"v1:broken"
    with pytest.raises(Problem, match="The key for Tavily can no longer be read. Enter it again."):
        await keys.value_of(runtime, ME, "tavily")


async def test_a_name_podium_does_not_know_is_refused(runtime):
    for call in (keys.store(runtime, ME, "bing", KEY), keys.forget(runtime, ME, "bing")):
        with pytest.raises(Problem) as problem:
            await call
        assert problem.value.status == 404


@pytest.mark.parametrize("typed", ["", "   ", "two words", "schlüssel-ohne-ende", "line\nbreak"])
async def test_what_cannot_be_a_key_is_refused(runtime, typed):
    with pytest.raises(Problem) as problem:
        await keys.store(runtime, ME, "tavily", typed)
    assert problem.value.kind == "invalid"


async def test_a_whole_document_pasted_as_a_key_is_refused(runtime, monkeypatch):
    """KMS, which encrypts keys when hosted, takes 4096 bytes and breaks off with an error of its own."""
    monkeypatch.setattr(keys, "encrypt", lambda _secret: pytest.fail("this is too long to encrypt"))
    for name, typed in (("brave", "k" * 5_000), ("searxng", "https://example.com/" + "a" * 5_000)):
        with pytest.raises(Problem, match="too long") as refused:
            await keys.store(runtime, ME, name, typed)
        assert refused.value.kind == "invalid"


async def test_searxng_takes_an_address(runtime):
    await keys.store(runtime, ME, "searxng", "http://127.0.0.1:8888/?q=copied#from-the-browser")
    assert await keys.value_of(runtime, ME, "searxng") == "http://127.0.0.1:8888"
    assert (await available(runtime))["searxng"].hint == "0.0.1:8888"


@pytest.mark.parametrize(
    "typed", ["localhost:8888", "ftp://example.org", "http://", "http://example.org:port", "https://me:pw@example.org"]
)
async def test_what_cannot_be_an_address_is_refused(runtime, typed):
    with pytest.raises(Problem) as problem:
        await keys.store(runtime, ME, "searxng", typed)
    assert problem.value.kind == "invalid"


def test_only_whole_web_addresses_without_a_password_count():
    assert keys.web_address(" https://example.org/a?b=c ").host == "example.org"
    with pytest.raises(ValueError, match="user name or password"):
        keys.web_address("https://me@example.org")
    with pytest.raises(ValueError, match="beginning with https"):
        keys.web_address("javascript:alert(1)")
