"""Requests that did not come from Podium's own page are refused."""

import os

import httpx2
import pytest

from app import pages
from app.config import host_name, settings
from app.main import create_app


@pytest.mark.parametrize("host", ["127.0.0.1:7635", "localhost:7635", "[::1]:7635", "LOCALHOST"])
async def test_this_computers_own_names_are_answered(visitor, host):
    assert (await visitor.get("/api/welcome", headers={"Host": host})).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:7635", "127.0.0.1.evil.example", "2130706433", ""])
async def test_any_other_name_is_refused(visitor, host):
    answer = await visitor.get("/api/welcome", headers={"Host": host})
    assert answer.status_code == 421
    assert answer.json()["error"]["kind"] == "wrong_host"


@pytest.mark.parametrize("host", ["192.168.1.20:7635", "100.101.102.103", "[fd7a:115c::1]:7635"])
async def test_an_ip_address_needs_no_setting_because_no_website_can_take_it_over(visitor, host):
    assert (await visitor.get("/api/welcome", headers={"Host": host})).status_code == 200
    foreign = {"Host": host, "Origin": "https://evil.example"}
    assert (await visitor.get("/api/welcome", headers=foreign)).status_code == 403


async def test_a_name_from_the_settings_is_answered(runtime, monkeypatch):
    names = "podium.tail1234.ts.net, other.example:8443, Anns-MacBook.local"
    monkeypatch.setattr(settings, "podium_allowed_hosts", names)
    app = create_app(runtime.port)
    app.state.runtime = runtime
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url="http://127.0.0.1") as browser:
        for host in ("podium.tail1234.ts.net", "other.example:8443", "anns-macbook.local:7635", "Anns-MacBook.local"):
            assert (await browser.get("/api/welcome", headers={"Host": host})).status_code == 200


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "http://127.0.0.1:3000", "http://localhost:7635", "null", "http://[evil"]
)
async def test_a_page_from_anywhere_else_is_refused(visitor, origin):
    answer = await visitor.post("/api/session", json={"password": "x"}, headers={"Origin": origin})
    assert answer.status_code == 403
    assert "access-control-allow-origin" not in answer.headers


async def test_podiums_own_page_is_answered_also_behind_https(visitor):
    own = {"Origin": "http://127.0.0.1:7635"}
    assert (await visitor.post("/api/session", json={"password": "x"}, headers=own)).status_code == 401
    proxied = {"Host": "localhost", "Origin": "https://localhost"}
    assert (await visitor.get("/api/welcome", headers=proxied)).status_code == 200


async def test_every_answer_tells_browsers_to_be_strict(visitor):
    for path in ("/api/welcome", "/api/nothing", "/"):
        headers = (await visitor.get(path)).headers
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["cross-origin-resource-policy"] == "same-origin"
        assert headers["x-dns-prefetch-control"] == "off"


@pytest.mark.parametrize(
    ("header", "name"), [("LocalHost:80", "localhost"), ("[::1]:80", "[::1]"), ("[::1]", "[::1]"), ("a.b", "a.b")]
)
def test_the_name_is_read_without_its_port(header, name):
    assert host_name(header) == name


CHANGED = {"script-src", "img-src", "connect-src", "frame-src"}  # by an account at Clerk


@pytest.fixture
def served(tmp_path):
    from fastapi import FastAPI

    from app import errors

    folder = tmp_path / "web"
    (folder / "assets").mkdir(parents=True)
    (folder / "index.html").write_text("<title>Podium</title>")
    (folder / "preview.html").write_text("<title>Preview</title>")
    (folder / "assets" / "app-1234.js").write_text("let a")
    (folder / "assets" / "icon.png").write_bytes(b"PNG")
    (tmp_path / "secret.txt").write_text("secret")
    app = FastAPI()
    errors.install(app)
    pages.install(app, folder)
    return app


@pytest.fixture
async def site(served):
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(served), base_url="http://podium") as browser:
        yield browser


async def test_every_address_opens_the_same_page_and_its_policy_blocks_other_sites(site):
    for path in ("/", "/c/123", "/settings/models"):
        answer = await site.get(path)
        assert "Podium" in answer.text
        assert "default-src 'none'" in answer.headers["content-security-policy"]
        assert answer.headers["cache-control"] == "no-cache"


async def test_the_page_has_its_policy_under_its_own_name_too(site):
    answer = await site.get("/index.html")
    assert "Podium" in answer.text
    assert "frame-ancestors 'none'" in answer.headers["content-security-policy"]


def test_only_the_place_where_people_sign_in_is_added_to_the_policy_of_the_page():
    alone = pages.content_policy()
    assert "https:" not in alone
    hosted = pages.content_policy("clerk.example.com").split("; ")
    named = {rule.split()[0]: rule.split()[1:] for rule in hosted}
    assert named["connect-src"] == ["'self'", "https://clerk.example.com"]
    assert "https://clerk.example.com" in named["script-src"]
    assert set(alone.split("; ")) - set(hosted) == {rule for rule in alone.split("; ") if rule.split()[0] in CHANGED}


async def test_a_preview_may_run_and_load_itself_again_but_reaches_no_site_and_nothing_of_podium(site):
    answer = await site.get("/preview")
    policy = answer.headers["content-security-policy"]
    assert "Preview" in answer.text
    assert policy.startswith("sandbox allow-scripts allow-forms; default-src 'none'; ")
    assert "http" not in policy
    assert "allow-same-origin" not in policy
    assert "'self'" not in policy.replace("frame-ancestors 'self'", "")
    assert answer.headers["connection-allowlist"] == "(response-origin)"


async def test_a_preview_reaches_exactly_the_sites_a_person_named(site):
    headers = (await site.get("/preview?site=cdn.jsdelivr.net&site=fonts.gstatic.com")).headers
    allowed = '(response-origin "https://cdn.jsdelivr.net" "https://fonts.gstatic.com")'
    assert headers["connection-allowlist"] == allowed
    scripts = next(rule for rule in headers["content-security-policy"].split("; ") if rule.startswith("script-src"))
    assert scripts.endswith("https://cdn.jsdelivr.net https://fonts.gstatic.com")


@pytest.mark.parametrize(
    "name",
    ["*.example.com", "x.example;script-src *", "https://x.example", "x.example/a", "localhost", "X.EXAMPLE", ""],
)
async def test_what_is_not_the_name_of_one_site_never_gets_into_the_policy(site, name):
    answer = await site.get("/preview", params={"site": name})
    assert answer.status_code == 422
    assert "content-security-policy" not in answer.headers


async def test_an_address_too_long_for_a_file_name_opens_the_page(site):
    for path in ("/c/" + "x" * 5_000, "/" + "x" * 300, "/a%00b"):
        assert (await site.get(path)).status_code == 200


async def test_the_name_localhost_leads_to_the_address_where_the_browser_is_signed_in(site):
    answer = await site.get("http://localhost:7635/c/123?find=bread")
    assert answer.headers["location"] == "http://127.0.0.1:7635/c/123?find=bread"


async def test_built_files_are_cached_for_good_and_missing_ones_are_errors(site):
    assert "immutable" in (await site.get("/assets/app-1234.js")).headers["cache-control"]
    assert (await site.get("/assets/app-0000.js")).status_code == 404


async def test_scripts_are_called_scripts_whatever_the_system_says(site, monkeypatch):
    """On Windows any program can say there that they are plain text, and then no browser runs them."""
    monkeypatch.setattr("starlette.responses.guess_type", lambda *_: ("text/plain", None))
    kinds = {path: (await site.get(path)).headers["content-type"] for path in ("/assets/app-1234.js", "/", "/preview")}
    assert [kind.partition(";")[0] for kind in kinds.values()] == ["text/javascript", "text/html", "text/html"]


@pytest.mark.parametrize(
    ("client", "offered", "packed"),
    [
        ("192.168.1.7", "gzip, deflate, br", "gzip"),
        ("192.168.1.7", "br", None),
        ("127.0.0.1", "gzip, deflate, br", None),  # packing takes longer than sending it within one computer
    ],
)
async def test_the_interface_is_packed_on_its_way_to_other_computers(served, client, offered, packed):
    transport = httpx2.ASGITransport(served, client=(client, 1234))
    async with httpx2.AsyncClient(transport=transport, base_url="http://podium") as browser:
        for path, text in {"/assets/app-1234.js": "let a", "/c/1": "<title>Podium</title>"}.items():
            answer = await browser.get(path, headers={"Accept-Encoding": offered})
            assert (answer.text, answer.headers.get("content-encoding")) == (text, packed)
            assert answer.headers["vary"] == "Accept-Encoding"
        picture = await browser.get("/assets/icon.png", headers={"Accept-Encoding": offered})
        assert (picture.content, picture.headers.get("content-encoding")) == (b"PNG", None)


async def test_a_new_build_is_sent_at_once_although_what_was_packed_is_kept(served, tmp_path):
    transport = httpx2.ASGITransport(served, client=("192.168.1.7", 1234))
    async with httpx2.AsyncClient(transport=transport, base_url="http://podium") as browser:
        assert (await browser.get("/")).headers["content-encoding"] == "gzip"
        index = tmp_path / "web" / "index.html"
        index.write_text("<title>Newer</title>")
        os.utime(index, (1, 1))
        assert (await browser.get("/")).text == "<title>Newer</title>"


@pytest.mark.parametrize("path", ["/..%2fsecret.txt", "/assets/..%2f..%2fsecret.txt", "/%2fetc%2fpasswd"])
async def test_files_outside_the_folder_stay_outside(site, path):
    assert "secret" not in (await site.get(path)).text


async def test_unknown_api_addresses_answer_with_an_error_not_a_page(visitor):
    answer = await visitor.get("/api/nothing/here")
    assert answer.status_code == 404
    assert answer.json()["error"]["kind"] == "not_found"


async def test_without_a_build_the_page_says_how_to_make_one(visitor, monkeypatch, tmp_path):
    from app import main

    monkeypatch.setattr(main, "WEB", tmp_path / "missing")
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(create_app()), base_url="http://127.0.0.1") as browser:
        answer = await browser.get("/")
        assert (await browser.get("/preview")).status_code == 404
    assert answer.status_code == 503
    assert "npm run build" in answer.text
