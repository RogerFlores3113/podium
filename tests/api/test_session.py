"""Signing in, and what the interface loads first."""

import pytest

from app import appkey
from app.api.session import _files_key
from app.auth import files_purpose
from app.config import settings
from app.launch import new_launch_code
from app.models import File


async def test_a_launch_code_works_once(visitor):
    code = new_launch_code()
    first = await visitor.post("/api/session", json={"code": code})
    visitor.headers["Authorization"] = f"Bearer {first.json()['token']}"
    assert (await visitor.get("/api/me")).status_code == 200
    again = await visitor.post("/api/session", json={"code": code})
    assert again.status_code == 401
    assert "podium open" in again.json()["error"]["message"]


async def test_a_password_signs_in_where_one_is_set(visitor, monkeypatch):
    assert (await visitor.post("/api/session", json={"password": ""})).status_code == 401
    monkeypatch.setattr(settings, "podium_password", "open sesame")
    assert (await visitor.get("/api/welcome")).json()["takes_password"]
    assert (await visitor.post("/api/session", json={"password": "wrong"})).status_code == 401
    assert (await visitor.post("/api/session", json={"password": "open sesame"})).json()["token"]


async def test_me_has_everything_the_interface_starts_with(client):
    me = (await client.get("/api/me")).json()
    assert (me["user_id"], me["guest"]) == ("local", False)
    assert me["abilities"] == {"connections": True, "mcp_programs": True, "modules": True}
    assert me["settings"]["memory"] is True
    assert appkey.verify(files_purpose(), me["files_key"])["user"] == "local"


@pytest.mark.parametrize(("mode", "days"), [("local", 400), ("hosted", 7)])
async def test_the_key_for_pictures_stays_the_same_all_day(client, monkeypatch, mode, days):
    monkeypatch.setattr(settings, "podium_mode", mode)
    day = 24 * 3600
    morning = 20_811 * day + 60
    monkeypatch.setattr("time.time", lambda: morning)
    key = _files_key("ann")
    monkeypatch.setattr("time.time", lambda: morning + day - 120)
    assert _files_key("ann") == key != _files_key("bob")
    monkeypatch.setattr("time.time", lambda: morning + day)
    assert _files_key("ann") != key
    monkeypatch.setattr("time.time", lambda: morning + (days - 1) * day)
    assert appkey.verify(files_purpose(), key)["user"] == "ann"
    monkeypatch.setattr("time.time", lambda: morning + days * day)
    assert appkey.verify(files_purpose(), key) is None


async def test_a_new_password_ends_the_old_addresses_of_pictures(client, runtime, monkeypatch):
    path = await runtime.storage.put("local", b"x")
    async with runtime.db.write() as session:
        file = File(user_id="local", name="x.txt", storage_path=path)
        session.add(file)
    address = f"/api/files/{file.id}/content?key={(await client.get('/api/me')).json()['files_key']}"
    assert (await client.get(address)).status_code == 200
    monkeypatch.setattr(settings, "podium_password", "a new one")
    assert (await client.get(address)).status_code == 401


async def test_a_change_of_settings_keeps_the_rest(client):
    await client.patch("/api/settings", json={"about": "A baker", "ui": {"theme": "ocean", "size": 2}})
    changed = (await client.patch("/api/settings", json={"memory": False, "ui": {"theme": None}})).json()
    assert (changed["about"], changed["memory"], changed["ui"]) == ("A baker", False, {"size": 2})
    assert (await client.get("/api/me")).json()["settings"] == changed


@pytest.mark.parametrize("wrong", [{"name_chats": "never"}, {"tool_rules": {"x": "perhaps"}}, {"memory": "sure"}])
async def test_a_setting_that_makes_no_sense_is_refused(client, wrong):
    assert (await client.patch("/api/settings", json=wrong)).status_code == 422


async def test_health_proves_which_podium_answers(visitor):
    first = (await visitor.get("/api/health", params={"nonce": "a"})).json()
    second = (await visitor.get("/api/health", params={"nonce": "b"})).json()
    assert first["proof"] != second["proof"] and first["version"]


async def test_the_local_podium_has_no_guests_and_no_accounts(visitor, monkeypatch):
    monkeypatch.setattr(settings, "clerk_jwks_url", "https://clerk.example.com/.well-known/jwks.json")
    monkeypatch.setattr(settings, "podium_mode", "local")
    welcome = (await visitor.get("/api/welcome")).json()
    assert (welcome["mode"], welcome["takes_guests"], welcome["clerk_key"]) == ("local", False, "")
    assert (await visitor.post("/api/guest/session")).status_code == 404


async def test_the_hosted_podium_tells_the_page_where_accounts_are(visitor, monkeypatch):
    monkeypatch.setattr(settings, "clerk_jwks_url", "https://clerk.example.com/.well-known/jwks.json")
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    welcome = (await visitor.get("/api/welcome")).json()
    assert welcome["mode"] == "hosted" and welcome["clerk_key"].startswith("pk_live_")
