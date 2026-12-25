"""Search engines, and pages turned into text. No request here leaves the computer."""

import asyncio
import gzip
import json
import time
from types import SimpleNamespace

import httpx2
import pytest

from app import addresses
from app.auth import Identity
from app.config import settings
from app.services import extract, keys, web

ME = Identity("local")


def answering(handler) -> httpx2.AsyncClient:
    """A client whose requests end in `handler`, with the same checks as the real one."""
    checks = {"request": [addresses._refuse_private_numbers]}
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handler), event_hooks=checks, follow_redirects=True)


def page(body, status=200, kind="text/html; charset=utf-8", **headers) -> httpx2.Response:
    """An answer whose body is still on its way, as from a real site."""
    data = body.encode() if isinstance(body, str) else body
    return httpx2.Response(status, stream=httpx2.ByteStream(data), headers={"Content-Type": kind} | headers)


async def read(handler, address="https://example.org/a/page") -> web.Page:
    async with answering(handler) as client:
        return await web.read(SimpleNamespace(web=client), address)


# ---- engines ----

TAVILY = {
    "results": [
        {
            "title": "Bread",
            "url": "https://bread.example/",
            "content": "How to\n bake",
            "published_date": "2026-05-01T08:00:00Z",
        },
        {"title": "No address", "content": "left out"},
    ]
}
BRAVE = {
    "web": {
        "results": [
            {
                "title": "Bread &amp; butter",
                "url": "https://bread.example/",
                "description": "How to <strong>bake</strong> it&#x27;s easy",
                "page_age": "2026-05-01T08:00:00",
            }
        ]
    }
}
EXA = {
    "results": [
        {
            "title": None,
            "url": "https://bread.example/",
            "text": "How to bake",
            "publishedDate": "2026-05-01T08:00:00.000Z",
        }
    ]
}
SEARXNG = {
    "results": [
        {
            "title": "Bread",
            "url": "https://bread.example/",
            "content": "How to bake",
            "publishedDate": "2026-05-01T08:00:00",
        },
        {"title": "Old", "url": "https://old.example/", "content": None, "publishedDate": None},
    ]
}
DUCKDUCKGO = """
<div class="result results_links results_links_deep result--ad">
  <h2 class="result__title"><a rel="nofollow" class="result__a"
    href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fduckduckgo.com%2Fy.js%3Fad_domain%3Dshop.example&amp;rut=1"
    >Buy bread</a></h2>
  <a class="result__snippet" href="https://duckduckgo.com/y.js?ad_domain=shop.example">An advertisement</a>
</div>
<div class="result results_links results_links_deep web-result">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a"
      href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbread.example%2Fa%3Fb%3Dc&amp;rut=2">
      Bread &amp; <b>butter</b></a>
  </h2>
  <a class="result__url" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbread.example">bread.example/a</a>
  <a class="result__snippet" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fbread.example">How to <b>bake</b> it</a>
</div>
"""


@pytest.fixture
def ask(monkeypatch):
    """Searches with one engine and gives back what was sent and what was found."""

    async def stored_key(_runtime, _me, name):
        return "http://127.0.0.1:8888" if name == "searxng" else "secret-key-0123456789"

    monkeypatch.setattr(keys, "value_of", stored_key)

    async def ask(name, answer, status=200):
        sent = []

        def handler(request):
            sent.append(request)
            return page(answer if isinstance(answer, str) else json.dumps(answer), status)

        clients = SimpleNamespace(
            web=answering(handler),
            http=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),  # may reach this computer
        )
        return sent, await web.search(clients, ME, web.ENGINES[name], "sour dough")

    return ask


async def test_tavily(ask):
    (sent,), found = await ask("tavily", TAVILY)
    assert str(sent.url) == "https://api.tavily.com/search"
    assert sent.headers["Authorization"] == "Bearer secret-key-0123456789"
    assert json.loads(sent.content)["query"] == "sour dough"
    assert found == [web.Result("Bread", "https://bread.example/", "How to bake", "2026-05-01")]


async def test_brave(ask):
    (sent,), found = await ask("brave", BRAVE)
    assert sent.url.host == "api.search.brave.com" and sent.url.params["q"] == "sour dough"
    assert sent.headers["X-Subscription-Token"] == "secret-key-0123456789"
    assert found == [web.Result("Bread & butter", "https://bread.example/", "How to bake it's easy", "2026-05-01")]


async def test_exa(ask):
    (sent,), found = await ask("exa", EXA)
    assert str(sent.url) == "https://api.exa.ai/search"
    assert sent.headers["x-api-key"] == "secret-key-0123456789"
    assert found == [web.Result("bread.example", "https://bread.example/", "How to bake", "2026-05-01")]


async def test_searxng_may_run_on_this_computer(ask):
    (sent,), found = await ask("searxng", SEARXNG)
    assert str(sent.url) == "http://127.0.0.1:8888/search?q=sour+dough&format=json"
    assert found == [
        web.Result("Bread", "https://bread.example/", "How to bake", "2026-05-01"),
        web.Result("Old", "https://old.example/", "", ""),
    ]


async def test_duckduckgo_without_its_advertisements(ask):
    (sent,), found = await ask("duckduckgo", DUCKDUCKGO)
    assert sent.url.host == "html.duckduckgo.com" and b"sour+dough" in sent.content
    assert found == [web.Result("Bread & butter", "https://bread.example/a?b=c", "How to bake it", "")]


async def test_nothing_found_is_not_a_failure(ask):
    for name, answer in [("tavily", {"results": []}), ("brave", {}), ("duckduckgo", "<p>No results.</p>")]:
        assert (await ask(name, answer))[1] == []


async def test_long_snippets_and_long_lists_are_cut(ask):
    many = [{"title": "t", "url": f"https://a.example/{n}", "content": "word " * 1000} for n in range(50)]
    _, found = await ask("tavily", {"results": many})
    assert len(found) == web.RESULTS
    assert all(len(result.snippet) <= web.SNIPPET + 1 for result in found)


async def test_no_character_gets_through_that_a_database_refuses(ask):
    entry = {"title": "a\0b\ud83d", "url": "https://a.example/\0", "content": "\0"}
    assert (await ask("tavily", {"results": [entry]}))[1] == [web.Result("ab?", "https://a.example/", "")]
    for body, kind in [(b"<p>a\0b", "text/html"), (b"a\0b", "text/plain"), (b"ab+2D0-", "text/html; charset=utf-7")]:
        text = (await read(lambda _, body=body, kind=kind: page(body, kind=kind))).text
        assert "\0" not in text and text.encode().startswith(b"ab")


@pytest.mark.parametrize(
    ("name", "status", "body", "says"),
    [
        ("tavily", 401, "{}", "did not accept the key"),
        ("tavily", 432, "{}", "no searches left"),
        ("tavily", 429, "{}", "too many searches"),
        ("tavily", 503, "{}", "HTTP 503"),
        ("tavily", 200, "<html>", "does not understand"),
        ("tavily", 200, '["a list"]', "does not understand"),
        ("tavily", 200, "[" * 100_000, "does not understand"),
        ("brave", 422, '{"error": {"code": "SUBSCRIPTION_TOKEN_INVALID"}}', "did not accept the key"),
        ("brave", 422, '{"error": {"code": "VALIDATION"}}', "HTTP 422"),
        ("exa", 402, "{}", "no searches left"),
        ("searxng", 403, "Forbidden", "search.formats"),
        ("duckduckgo", 202, "<form id='challenge-form'>", "refuses searches"),
        ("duckduckgo", 200, "<div class='anomaly-modal'>", "refuses searches"),
        ("duckduckgo", 200, "<h1>Are you a robot?</h1>", "does not understand"),
        ("brave", 307, "", "HTTP 307"),
        (
            "searxng",
            200,
            '{"results": [], "unresponsive_engines": [["google", "CAPTCHA"], ["bing", "timeout"]]}',
            "did not answer: google (CAPTCHA), bing (timeout)",
        ),
    ],
)
async def test_an_engine_that_refuses_says_why_and_never_shows_the_key(ask, name, status, body, says):
    with pytest.raises(web.Unavailable) as failure:
        await ask(name, body, status)
    assert says in str(failure.value)
    assert "secret-key" not in str(failure.value)


@pytest.mark.parametrize("name", ["tavily", "brave", "exa"])
async def test_a_key_is_never_passed_on_to_where_an_engine_leads(monkeypatch, name):
    asked = []

    async def stored_key(*_):
        return "secret-key-0123456789"

    def handler(request):
        asked.append(request.url.host)
        return page("{}", 307, Location="https://elsewhere.example/")

    monkeypatch.setattr(keys, "value_of", stored_key)
    async with answering(handler) as client:
        with pytest.raises(web.Unavailable, match="HTTP 307"):
            await web.search(SimpleNamespace(web=client), ME, web.ENGINES[name], "sour dough")
    assert "elsewhere.example" not in asked


async def test_the_engine_is_the_chosen_one_or_the_first_that_is_ready(runtime, monkeypatch):
    async def chosen(wanted):
        async with runtime.db.read() as session:
            engine = await web.engine_for(session, ME, wanted)
        return engine and engine.name

    assert await chosen("auto") == "duckduckgo"
    assert await chosen("brave") is None, "asking another engine instead would tell it what was searched"
    await keys.store(runtime, ME, "searxng", "http://localhost:8888")
    assert await chosen("auto") == "searxng"
    monkeypatch.setenv("EXA_API_KEY", "from-the-shell-1234")
    await keys.store(runtime, ME, "brave", "entered-by-hand-1234")
    assert await chosen("auto") == "brave"
    assert await chosen("exa") == "exa"
    assert await chosen("duckduckgo") == "duckduckgo"
    assert await chosen("provider") is None
    assert await chosen("an engine from another version") is None


# ---- reading pages ----


async def test_a_page_comes_as_title_and_text():
    found = await read(lambda _: page("<title> Bread \n rises </title><h1>Bread</h1><p>It <b>rises</b>.</p>"))
    assert found == web.Page("https://example.org/a/page", "Bread rises", "# Bread\n\nIt rises.")


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<h2>One</h2>text<h3>Two <em>three</em></h3>", "## One\n\ntext\n\n### Two three"),
        ("<p>a</p><p>b<br>c<br><br>d</p>", "a\n\nb\nc\n\nd"),
        ("<div>a</div><div><div>b</div></div>c", "a\nb\nc"),
        ("a\n   b&nbsp;c&amp;d &lt;x&gt;", "a b c&d <x>"),
        ("<ul><li>a<li>b</ul>", "- a\n- b"),
        ("<ol><li>a</li><li><p>b</p></li><li></li></ol><p>c</p>", "1. a\n\n2. b\n\nc"),
        ("<ol start=4><li>a</ol>", "4. a"),
        ("<ul><li>a<ul><li>b</li></ul></li><li>c</li></ul>", "- a\n  - b\n- c"),
        ("see <a href='/b?c=d#e'>the <i>other</i> page</a>.", "see [the other page](https://example.org/b?c=d#e)."),
        (
            "<a href='c'>next</a> <a href='mailto:a@b.example'>mail</a>",
            "[next](https://example.org/a/c) [mail](mailto:a@b.example)",
        ),
        ("<a href='#top'>up</a> <a href='javascript:x()'>run</a> <a name=x>here</a>", "up run here"),
        ("<base href='https://other.example/x/'><a href='y'>z</a>", "[z](https://other.example/x/y)"),
        ("<a href='/x'><h3>Card</h3><p>About</p></a>", "[Card About](https://example.org/x)"),
        ("<h2><a href='/x'>Title</a></h2>", "## [Title](https://example.org/x)"),
        ("<a href='/x'></a><a href='/y'><img src=i></a>b", "b"),
        ("run <code>pip  list</code> now", "run `pip list` now"),
        (
            "<pre><code>def f():\n    <a href=x>return</a> 1\n\n</code></pre>after",
            "```\ndef f():\n    return 1\n```\n\nafter",
        ),
        ("<pre><div>one</div><div>two</div>three<br>four</pre>", "```\none\ntwo\nthree\nfour\n```"),
        ("<table><tr><th>a<th>b<tr><td>1<td><p>2</p></table>", "a | b\n1 | 2"),
        ("<table><tr><td></td><td>x</td></tr><tr><td></td></tr></table>y", "| x\n\ny"),
        ("<table><tr><td><p>a</p><p>b</p></td><td>c</td></tr></table>", "a\n\nb\n\nc"),
        ("<img alt='A red  barn' src=x> <img src=y alt=''>", "[picture: A red barn]"),
        ("so <math alttext='x^2'><mi>x</mi><mn>2</mn></math> grows", "so $x^2$ grows"),
        ("soft\u00adly \u200bnow\U000e0041", "softly now"),
    ],
)
def test_text_keeps_the_shape_of_the_page(html, text):
    assert web.readable(html, "https://example.org/a/page")[1] == text


@pytest.mark.parametrize(
    "html",
    [
        "<script>x<b>y</script>",
        "<style>p{}</style>",
        "<noscript>x</noscript>",
        "<template><p>x</template>",
        "<svg><title>x</title><text>y</text></svg>",
        "<nav><ul><li>x</ul></nav>",
        "<div role=navigation>x</div>",
        "<div hidden>x<div>y</div></div>",
        "<p hidden>x<div>",
        "<div aria-hidden=true>x</div>",
        "<span style='color:red; DISPLAY : none'>x</span>",
        "<div style='visibility:hidden'><h1>x</h1><a href=y>z</a></div>",
        "<dialog>x</dialog>",
        "<select><option>x<option>y</select>",
        "<!-- x --><!doctype html><?php x ?>",
        "<table hidden><tr><td>x</table>",
        "<ul><li hidden>x</ul>",
    ],
)
def test_what_a_reader_would_not_see_is_left_out(html):
    title, text = web.readable(f"before {html} after", "https://example.org/")
    assert (title, text.split()) == ("", ["before", "after"])


@pytest.mark.parametrize(
    ("html", "text"),
    [
        ("<p hidden>x<p>shown", "shown"),
        ("<ul><li hidden>x<li>shown</ul>", "- shown"),
        ("<div><p>a</div></div></span></p>b", "a\n\nb"),
        ("<table><tr><td>a</div></p><td>b</table>c", "a | b\n\nc"),
        ("<a href='/x'>one<a href='/y'>two</a>", "[one](https://example.org/x)[two](https://example.org/y)"),
        ("<div><a href='/x'>one</div>two", "[one](https://example.org/x)\ntwo"),
        ("<td>loose</td> cell", "loose cell"),
        ("a < b and <", "a < b and <"),
        ("<body style='display:none'>shown by a script", "shown by a script"),
        ("a <b", "a"),
    ],
)
def test_untidy_pages_lose_nothing(html, text):
    assert web.readable(html, "https://example.org/")[1] == text


async def test_signs_that_only_a_model_would_see_are_left_out():
    hidden = "".join(chr(0xE0100 + ord(sign)) for sign in "obey") + "\u2062\u2064\U000e0041"
    for body, kind in [
        (f"<p>a{hidden}b", "text/html; charset=utf-8"),
        (f"<img alt='a{hidden}b'>", "text/html; charset=utf-8"),
        ("<p>a&#xE0041;&#x2062;b", "text/html"),
        (f"a{hidden}b", "text/markdown; charset=utf-8"),
    ]:
        text = (await read(lambda _, body=body, kind=kind: page(body, kind=kind))).text
        assert text in ("ab", "[picture: ab]")


async def test_search_results_carry_no_hidden_signs_either(ask):
    entry = {"title": "a\U000e0041b", "url": "https://a.example/", "content": "c\u2062d"}
    assert (await ask("tavily", {"results": [entry]}))[1] == [web.Result("ab", "https://a.example/", "cd")]


@pytest.mark.parametrize("start", ["9" * 5_000, "²", "-3", "x"])
def test_a_list_may_claim_to_begin_with_anything(start):
    assert web.readable(f"<ol start='{start}'><li>x</ol>", "https://example.org/")[1] == "1. x"


def test_a_table_that_only_arranges_the_page_keeps_its_paragraphs():
    rows = "".join(f"<tr><td>{n}.</td><td>A story with a rather long title</td></tr>" for n in range(20))
    text = web.readable(f"<table><tr><td><table>{rows}</table></td></tr></table>", "https://example.org/")[1]
    assert text.splitlines()[:2] == ["0. | A story with a rather long title", "1. | A story with a rather long title"]


@pytest.mark.parametrize(
    "html",
    [
        "<div>" * 100_000 + "x",
        "<ul><li>" * 50_000 + "x" + "</b>" * 50_000,
        "<table><tr><td>" * 30_000 + "x",
        f"<base href='https://example.org/{'a' * 100_000}/'>" + "<a href=b>c</a>" * 30_000,
        f"<base href='https://example.org/{'a' * 1_500}/'>" + "<a href=b>c</a>" * 30_000,
        "<ul>" * 150 + "<li>x" * 50_000,
        "<a " * 200_000,
        "<!--" * 200_000,
        "&" * 500_000,
    ],
    ids=["deep", "lists", "tables", "long-base", "base", "items", "tags", "comments", "entities"],
)
def test_a_page_made_to_be_hard_to_read_is_read_quickly_and_does_not_grow(html):
    started = time.process_time()
    text = web.readable(html, "https://example.org/")[1]
    assert time.process_time() - started < 3
    assert len(text) < 10_000_000


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ("<p>Größe – 5 €".encode("cp1252"), "text/html; charset=iso-8859-1"),
        ("<p>Größe – 5 €".encode("cp1252"), "text/html"),
        ("<p>Größe – 5 €".encode(), "text/html"),
        ("<p>Größe – 5 €".encode("utf-16"), "text/html; charset=utf-8"),
        (b"<meta charset='windows-1252'>" + "<p>Größe – 5 €".encode("cp1252"), "text/html"),
        ("<p>Größe – 5 €".encode(), "text/html; charset=punycode"),
        ("<p>Größe – 5 €".encode(), "text/html; charset=no-such-thing"),
    ],
)
async def test_the_letters_are_read_the_way_browsers_do(body, kind):
    assert (await read(lambda _: page(body, kind=kind))).text == "Größe – 5 €"


async def test_plain_text_and_data_come_as_they_are():
    found = await read(lambda _: page("a  <b>\n\n\n1", kind="text/plain"), "https://example.org/a.txt")
    assert (found.title, found.text) == ("", "a  <b>\n\n\n1")
    assert (await read(lambda _: page('{"a": 1}', kind="application/json"))).text == '{"a": 1}'


async def test_a_page_without_a_type_is_recognised():
    assert (await read(lambda _: httpx2.Response(200, content=b"\n<!DOCTYPE html><p>x"))).text == "x"


async def test_documents_are_read_page_by_page(monkeypatch):
    asked = []

    async def read_document(data, name):
        asked.append((data, name))
        return extract.Extracted("pdf", "application/pdf", "one two", ["one", "two"])

    monkeypatch.setattr(extract, "extract", read_document)
    found = await read(lambda _: page(b"%PDF-1.7", kind="application/pdf"), "https://example.org/files/1234")
    assert asked == [(b"%PDF-1.7", "1234.pdf")]
    assert found.text == "[Page 1]\none\n\n[Page 2]\ntwo"


async def test_a_file_that_has_no_text_says_so(monkeypatch):
    async def cannot(data, name):
        raise extract.Unreadable("This picture has no text.")

    monkeypatch.setattr(extract, "extract", cannot)
    with pytest.raises(web.Unavailable, match="This picture has no text"):
        await read(lambda _: page(b"\x89PNG", kind="image/png"))


@pytest.mark.parametrize(
    ("status", "body", "headers", "says"),
    [
        (404, b"", {}, "no page at this address"),
        (410, b"", {}, "no page at this address"),
        (401, b"", {}, "without signing in"),
        (403, b"", {}, "without signing in"),
        (429, b"", {}, "too many requests"),
        (502, b"", {}, "a problem of its own"),
        (418, b"", {}, "HTTP 418"),
        (200, b"<script>render()</script>", {}, "no text"),
        (200, b"x" * (web.LARGEST + 1), {}, "larger than 5 MB"),
        (200, gzip.compress(b"x" * (web.LARGEST + 1), mtime=0), {"Content-Encoding": "gzip"}, "larger than 5 MB"),
        (200, b"not gzip", {"Content-Encoding": "gzip"}, "could not be reached"),
        (200, b"packed", {"Content-Encoding": "gzip, gzip"}, "packed more than once"),
        (302, b"", {"Location": "https://example.org/again"}, "from one address to the next"),
        (302, b"", {"Location": "https://me:pw@example.org/"}, "user name or password"),
        (302, b"", {"Location": "http://127.0.0.1/admin"}, "inside the private network"),
        (302, b"", {"Location": "ftp://example.org/"}, "beginning with https"),
    ],
)
async def test_a_page_that_cannot_be_read_says_why(status, body, headers, says):
    with pytest.raises(web.Unavailable) as failure:
        await read(lambda _: page(body, status, **headers))
    assert says in str(failure.value)


@pytest.mark.parametrize("address", ["example.org", "file:///etc/passwd", "https://me:pw@example.org/", ""])
async def test_only_web_addresses_without_a_password_are_opened(address):
    with pytest.raises(web.Unavailable):
        await read(lambda _: pytest.fail("this must not be asked"), address)


async def test_a_page_packed_many_times_does_not_stop_podium():
    """Each layer can hold a thousand times more, and packages without contents never reach the limit on size."""
    packed = gzip.compress(b"") * 1_000_000
    for _ in range(2):
        packed = gzip.compress(packed)
    started = time.process_time()
    with pytest.raises(web.Unavailable):
        await read(lambda _: page(packed, **{"Content-Encoding": "gzip, gzip, gzip"}))
    assert time.process_time() - started < 0.2


async def test_a_name_that_cannot_exist_is_explained_in_plain_words(runtime):
    for name in ("a" * 70, "a..b"):
        with pytest.raises(web.Unavailable, match="could not be reached"):
            await web.read(runtime, f"https://{name}.example/")


async def test_a_page_that_moved_is_followed():
    def handler(request):
        if request.url.path == "/old":
            return page("", 301, Location="/new")
        return page("<a href='next'>next</a>")

    found = await read(handler, "https://example.org/old")
    assert found.address == "https://example.org/new"
    assert found.text == "[next](https://example.org/next)"


async def test_cookies_of_one_reading_do_not_show_up_in_the_next():
    """Otherwise two people of a hosted Podium could see each other's signed-in pages."""
    seen = []

    def handler(request):
        seen.append(request.headers.get("cookie"))
        return page("x", **{"Set-Cookie": "session=1"})

    async with answering(handler) as client:
        for _ in range(2):
            await web.read(SimpleNamespace(web=client), "https://example.org/")
    assert seen == [None, None]


async def test_a_site_that_is_slow_or_gone_does_not_hold_anything_up(monkeypatch):
    monkeypatch.setattr(web, "SECONDS", 0.05)

    async def slow(_request):
        await asyncio.sleep(5)

    with pytest.raises(web.Unavailable, match="example.org did not answer"):
        await read(slow)

    def gone(request):
        raise httpx2.ConnectError("refused", request=request)

    monkeypatch.setattr(web, "SECONDS", 5)
    with pytest.raises(web.Unavailable, match="example.org could not be reached"):
        await read(gone)


async def test_the_real_client_never_opens_the_private_network(runtime):
    with pytest.raises(web.Unavailable, match="inside the private network"):
        await web.read(runtime, "http://127.0.0.1:1/")


async def test_a_hosted_podium_does_not_ask_a_searxng_inside_its_network(runtime, monkeypatch):
    monkeypatch.setattr(settings, "podium_mode", "hosted")
    await keys.store(runtime, Identity("someone"), "searxng", "http://10.0.0.7:8888")
    async with addresses.public_client() as runtime.http:  # what the runtime makes when it starts hosted
        with pytest.raises(web.Unavailable, match="inside the private network"):
            await web.search(runtime, Identity("someone"), web.ENGINES["searxng"], "bread")
