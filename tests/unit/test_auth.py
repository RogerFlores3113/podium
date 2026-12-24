"""Getting in, and staying out."""

import json
import time

import httpx2
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select

from app import auth, config
from app.auth import Identity, SignInDesk, identify, new_guest, new_session
from app.errors import Problem
from app.launch import new_launch_code
from app.models import User


async def test_a_launch_code_signs_in_once(visitor):
    code = new_launch_code()
    first = await visitor.post("/api/session", json={"code": code})
    assert await identify(first.json()["token"]) == Identity("local")
    second = await visitor.post("/api/session", json={"code": code})
    assert second.status_code == 401
    assert "podium open" in second.json()["error"]["message"]


async def test_a_made_up_code_is_refused(visitor):
    assert (await visitor.post("/api/session", json={"code": "abc.def"})).status_code == 401


async def test_the_password_signs_in_and_a_new_password_signs_everyone_out(visitor, monkeypatch):
    monkeypatch.setattr(config.settings, "podium_password", "correct horse")
    wrong = await visitor.post("/api/session", json={"password": "battery"})
    assert wrong.status_code == 401
    token = (await visitor.post("/api/session", json={"password": "correct horse"})).json()["token"]
    assert await identify(token) == Identity("local")
    monkeypatch.setattr(config.settings, "podium_password", "changed")
    with pytest.raises(Problem):
        await identify(token)


async def test_without_a_password_set_an_empty_one_does_not_work(visitor):
    assert (await visitor.post("/api/session", json={"password": ""})).status_code == 401


def test_too_many_wrong_tries_have_to_wait(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_password", "right")
    desk = SignInDesk()
    for _ in range(SignInDesk.WRONG_TRIES):
        with pytest.raises(Problem, match="not right"):
            desk.with_password("wrong")
    with pytest.raises(Problem, match="Too many") as refused:
        desk.with_password("right")
    assert refused.value.status == 429
    assert 0 < refused.value.extra["retry_after"] <= SignInDesk.WINDOW + 1


def test_wrong_passwords_of_somebody_else_do_not_keep_the_owner_out(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_password", "right")
    desk = SignInDesk()
    for _ in range(SignInDesk.WRONG_TRIES):
        with pytest.raises(Problem):
            desk.with_password("wrong")
    assert desk.with_code(new_launch_code())


def test_wrong_codes_do_not_lock_the_password(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_password", "right")
    desk = SignInDesk()
    for _ in range(SignInDesk.WRONG_TRIES):
        with pytest.raises(Problem, match="podium open"):
            desk.with_code("made.up")
    assert desk.with_password("right")


async def test_a_token_for_something_else_is_not_a_session():
    with pytest.raises(Problem):
        await identify(new_launch_code())


async def test_garbage_is_not_a_session(client):
    for header in ("", "Bearer", "Bearer x", "Basic abc", f"Bearer {new_session()}x"):
        answer = await client.get("/api/openapi.json", headers={"Authorization": header})
        assert answer.status_code == 200, "the API description is open"
    with pytest.raises(Problem):
        await identify(new_session() + "x")


@pytest.fixture
def hosted(monkeypatch):
    monkeypatch.setattr(config.settings, "podium_mode", "hosted")
    monkeypatch.setattr(config.settings, "guest_jwt_secret", "s" * 32)


async def test_a_guest_gets_a_token_that_ends(db, hosted):
    token, ends = await new_guest(db)
    identity = await identify(token)
    assert identity.guest and identity.user_id.startswith("guest_")
    assert ends == pytest.approx(time.time() + 24 * 3600, abs=5)
    async with db.read() as session:
        assert await session.scalar(select(func.count()).where(User.is_guest)) == 1


async def test_guest_tokens_that_are_old_forged_or_name_someone_else_are_refused(hosted):
    def token(secret="s" * 32, **claims):
        claims = {"sub": "guest_1", "is_guest": True, "exp": time.time() + 60} | claims
        return jwt.encode(claims, secret, algorithm="HS256")

    assert await identify(token()) == Identity("guest_1", guest=True)
    for bad in (token(exp=time.time() - 60), token(secret="t" * 32), token(sub="user_abc"), token(is_guest=False)):
        with pytest.raises(Problem):
            await identify(bad)


@pytest.fixture(scope="module")
def clerks_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def clerk(hosted, clerks_key, monkeypatch):
    """Clerk's list of keys, without asking for it over the network."""
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(clerks_key.public_key())) | {"kid": "one", "use": "sig"}
    keys = jwt.PyJWKClient("https://clerk.example/jwks.json")
    monkeypatch.setattr(keys, "fetch_data", lambda: {"keys": [public]})
    monkeypatch.setattr(auth, "_clerk_keys", lambda: keys)

    def token(key=clerks_key, kid="one", **claims):
        claims = {"sub": "user_abc", "exp": time.time() + 60} | claims
        given = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(given, key, algorithm="RS256", headers={"kid": kid})

    token.keys = keys
    return token


async def test_a_session_of_clerk_names_the_person(clerk):
    assert await identify(clerk()) == Identity("user_abc")


async def test_tokens_that_are_no_session_of_clerk_are_refused(clerk):
    somebodys = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    tokens = {
        "old": clerk(exp=time.time() - 60),
        "without an end": clerk(exp=None),
        "made for another service": clerk(aud="supabase"),
        "for nobody": clerk(sub=None),
        "signed by somebody else": clerk(key=somebodys),
        "signed with an unknown key": clerk(kid="two"),
        "not signed": jwt.encode({"sub": "user_abc"}, None, algorithm="none"),
    }
    for what, token in tokens.items():
        with pytest.raises(Problem) as refused:
            await identify(token)
        assert refused.value.status == 401, what


async def test_while_clerk_does_not_answer_nobody_is_told_to_sign_in_again(clerk, monkeypatch):
    def silence():
        raise jwt.PyJWKClientConnectionError("no answer")

    monkeypatch.setattr(clerk.keys, "fetch_data", silence)
    with pytest.raises(Problem, match="Try again in a minute") as refused:
        await identify(clerk())
    assert refused.value.status == 503


async def test_a_local_session_means_nothing_to_hosted_podium(hosted):
    token = new_session()
    with pytest.raises(Problem):
        await identify(token)


@pytest.mark.parametrize(
    ("address", "key"),
    [
        # As buildPublishableKey of @clerk/shared spells them.
        ("https://clerk.clerk.dev/.well-known/jwks.json", "pk_live_Y2xlcmsuY2xlcmsuZGV2JA"),
        (
            "https://foo-bar-13.clerk.accounts.dev/.well-known/jwks.json",
            "pk_test_Zm9vLWJhci0xMy5jbGVyay5hY2NvdW50cy5kZXYk",
        ),
        ("", ""),
    ],
)
def test_the_key_for_the_page_comes_from_the_address_of_clerks_keys(monkeypatch, address, key):
    monkeypatch.setattr(config.settings, "clerk_jwks_url", address)
    assert auth.clerk_key() == key


async def test_a_person_gets_one_row_however_often_they_come(db):
    for _ in range(3):
        await auth.ensure_user(db, Identity("user_abc"))
    async with db.read() as session:
        assert await session.scalar(select(func.count()).select_from(User)) == 1


async def test_guest_sign_in_exists_only_when_hosted(visitor):
    answer: httpx2.Response = await visitor.post("/api/guest/session")
    assert answer.status_code == 404
