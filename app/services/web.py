"""Searching the web, and pages turned into text that a model can read."""

import asyncio
import codecs
import json
import mimetypes
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import astuple, dataclass, field
from html import unescape
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import parse_qs, urldefrag, urljoin, urlsplit

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession

from app.addresses import PrivateAddress
from app.auth import Identity
from app.runtime import Runtime
from app.services import keys

SECONDS = 20
LARGEST = 5_000_000  # bytes of a page
REDIRECTS = 10
RESULTS = 8
SNIPPET = 800  # characters


class Unavailable(Exception):
    """The web did not give what was asked for. The text says why, to the model and to the person."""


# ---- asking ----


async def _fetch(
    client: httpx2.AsyncClient, request: httpx2.Request, *, follow: bool = True
) -> tuple[httpx2.Response, bytes]:
    """The answer and its body. Without `follow` a redirect is an answer like any other.

    Redirects are followed here and not by the client, which would read the body of each one,
    however long it is, and pass on the cookies that sites set for other readers.
    """
    host = request.url.host
    try:
        async with asyncio.timeout(SECONDS):
            for _ in range(REDIRECTS):
                request.headers.pop("Cookie", None)
                response = await client.send(request, stream=True, follow_redirects=False)
                try:
                    if response.next_request is None or not follow:
                        return response, await _body(response)
                finally:
                    await response.aclose()
                request = response.next_request
                keys.web_address(str(request.url))
    except PrivateAddress as error:
        raise Unavailable(str(error)) from error
    except (TimeoutError, httpx2.TimeoutException) as error:
        raise Unavailable(f"{host} did not answer within {SECONDS} seconds.") from error
    except (httpx2.HTTPError, UnicodeError) as error:  # the second is for names that cannot exist
        raise Unavailable(f"{host} could not be reached.") from error
    except ValueError as error:
        raise Unavailable(str(error)) from error
    raise Unavailable(f"{host} only leads from one address to the next, never to a page.")


async def _body(response: httpx2.Response) -> bytes:
    # A few bytes packed several times over can keep the computer busy for minutes and still hold nothing,
    # so that neither the limit on size nor the one on time ends it. No honest site does this.
    if len(response.headers.get_list("content-encoding", split_commas=True)) > 1:
        raise Unavailable("This page is packed more than once, which Podium does not open.")
    body = bytearray()
    async for piece in response.aiter_bytes():
        body += piece
        if len(body) > LARGEST:
            raise Unavailable(f"This page is larger than {LARGEST // 1_000_000} MB, more than Podium reads.")
    return bytes(body)


# ---- search engines ----


@dataclass(frozen=True, slots=True)
class Result:
    title: str
    url: str
    snippet: str
    date: str = ""  # empty when the engine does not know it


@dataclass(frozen=True, slots=True)
class Engine:
    name: str  # its key is stored under the same name
    title: str
    description: str  # for the person who chooses one
    needs: Literal["key", "address"] | None
    request: Callable[[str, str], dict]  # what to send for a question, with the key or the address
    results: Callable[[bytes], list[Result]]  # what its answer says
    refusals: dict[int, str] = field(default_factory=dict)  # what a status code means here and nowhere else


async def engine_for(session: AsyncSession, me: Identity, wanted: str) -> Engine | None:
    """The engine to search with. None when the chosen one lacks something, or the provider searches.

    Another engine never steps in for the chosen one: it would learn what the person looks for.
    """
    ready = await ready_engines(session, me)
    if wanted == "auto":
        return ready[0]  # the last one needs nothing, so there always is one
    return next((engine for engine in ready if engine.name == wanted), None)


async def ready_engines(session: AsyncSession, me: Identity) -> list[Engine]:
    """The engines that have what they need, in the order in which "auto" prefers them."""
    available = await keys.available(session, me)
    return [engine for engine in ENGINES.values() if engine.needs is None or engine.name in available]


async def search(runtime: Runtime, me: Identity, engine: Engine, question: str) -> list[Result]:
    """What the engine finds, best first. Raises Unavailable when it refuses."""
    key = await keys.value_of(runtime, me, engine.name) if engine.needs else ""
    # Only a server of the person's own may stand in their network, and only while Podium does, too.
    client = runtime.http if engine.needs == "address" else runtime.web
    # A key belongs to the engine alone, and would travel along to wherever a redirect leads.
    request = client.build_request(**engine.request(question, key))
    response, body = await _fetch(client, request, follow=engine.needs != "key")
    if response.status_code != 200:
        raise Unavailable(_refusal_of(engine, response.status_code, body))
    try:
        return [Result(*map(_visible, astuple(result))) for result in engine.results(body)[:RESULTS]]
    except (ValueError, TypeError, AttributeError, RecursionError) as error:
        raise Unavailable(_strange(engine.title)) from error


def _strange(title: str) -> str:
    return f"{title} gave an answer that Podium does not understand."


def _refusal_of(engine: Engine, status: int, body: bytes) -> str:
    if status in engine.refusals:
        return engine.refusals[status]
    if status in (401, 403) or b"TOKEN_INVALID" in body:  # Brave says it with 422
        return f"{engine.title} did not accept the key. It has to be entered again in the settings."
    if status in (402, 432, 433):
        return f"The account at {engine.title} has no searches left."
    if status == 429:
        return f"{engine.title} gets too many searches at the moment. Try again in a minute."
    return f"{engine.title} could not search (HTTP {status})."


def _found(entries: list[dict], **names: str) -> list[Result]:
    """Results from what an engine calls the snippet and the date."""
    return [
        Result(
            title=_line(entry.get("title")) or urlsplit(entry["url"]).netloc,
            url=entry["url"],
            snippet=_shortened(_line(entry.get(names["snippet"]))),
            date=_day(entry.get(names["date"])),
        )
        for entry in entries
        if str(entry.get("url")).startswith(("https://", "http://"))
    ]


def _line(text: str | None) -> str:
    return " ".join((text or "").split())


def _storable(text: str) -> str:
    """Without the two things that no database keeps: zero bytes, and halves of characters."""
    return text.replace("\0", "").encode(errors="replace").decode()


# Soft hyphens would break words apart. The others show nothing at all, and could carry a message that
# only a model reads.
_INVISIBLE = dict.fromkeys([0xAD, 0x200B, *range(0x2060, 0x2065), 0xFEFF, *range(0xE0000, 0xE1000)])


def _visible(text: str) -> str:
    return _storable(text).translate(_INVISIBLE)


def _shortened(text: str) -> str:
    return text if len(text) <= SNIPPET else text[:SNIPPET].rstrip() + "…"


def _day(moment: str | None) -> str:
    """The day of a time stamp. Anything else, like "3 days ago", stays as it is."""
    return moment[:10] if moment and re.match(r"\d{4}-\d{2}-\d{2}", moment) else moment or ""


def _tavily(body: bytes) -> list[Result]:
    return _found(json.loads(body).get("results") or [], snippet="content", date="published_date")


def _brave(body: bytes) -> list[Result]:
    entries = (json.loads(body).get("web") or {}).get("results") or []
    plain = [entry | {name: _without_tags(entry.get(name)) for name in ("title", "description")} for entry in entries]
    return _found(plain, snippet="description", date="page_age")


def _without_tags(text: str | None) -> str:
    return unescape(re.sub(r"</?\w+>", "", text or ""))


def _exa(body: bytes) -> list[Result]:
    return _found(json.loads(body).get("results") or [], snippet="text", date="publishedDate")


def _searxng(body: bytes) -> list[Result]:
    answer = json.loads(body)
    found = _found(answer.get("results") or [], snippet="content", date="publishedDate")
    if not found and (silent := answer.get("unresponsive_engines")):
        names = ", ".join(f"{name} ({reason})" for name, reason in silent)
        raise Unavailable(f"SearXNG found nothing, but some of its engines did not answer: {names}.")
    return found


def _duckduckgo(body: bytes) -> list[Result]:
    page = _DuckDuckGoPage()
    page.feed(body.decode(errors="replace"))
    page.close()
    if not page.found and b"anomaly" in body:
        raise Unavailable(DUCKDUCKGO_REFUSES)
    if not page.found and not _NO_RESULTS.search(body):
        raise Unavailable(_strange("DuckDuckGo"))
    return _found([entry | {"url": _behind(entry["url"])} for entry in page.found], snippet="snippet", date="date")


_NO_RESULTS = re.compile(rb"no[\s-]+(more[\s-]+)?results", re.IGNORECASE)  # it says so when there are none


def _behind(link: str) -> str:
    """Results lead through DuckDuckGo, with the real address as a parameter. Advertisements stay there."""
    target = (parse_qs(urlsplit(link).query).get("uddg") or [link])[0]
    return "" if urlsplit(target).netloc.endswith("duckduckgo.com") else target


class _DuckDuckGoPage(HTMLParser):
    """Its page for browsers without scripts. The class names are all there is to hold on to."""

    def __init__(self):
        super().__init__()
        self.found: list[dict] = []
        self._field: str | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        names = (attributes.get("class") or "").split()
        if "result__a" in names:
            self.found.append({"url": attributes.get("href") or "", "title": "", "snippet": ""})
            self._field = "title"
        elif "result__snippet" in names and self.found:
            self._field = "snippet"

    def handle_endtag(self, tag):
        if tag in ("a", "div", "td"):  # either can hold a title or a snippet, and only <b> stands inside
            self._field = None

    def handle_data(self, data):
        if self._field:
            self.found[-1][self._field] += data


DUCKDUCKGO_REFUSES = (
    "DuckDuckGo refuses searches from programs at the moment. "
    "Try again later, or enter a key for Tavily, Brave or Exa in the settings."
)

ENGINES = {
    engine.name: engine
    for engine in (
        Engine(
            name="tavily",
            title="Tavily",
            description="Made for AI apps, with long excerpts. Needs a key.",
            needs="key",
            request=lambda question, key: {
                "method": "POST",
                "url": "https://api.tavily.com/search",
                "headers": {"Authorization": f"Bearer {key}"},
                "json": {"query": question, "max_results": RESULTS, "search_depth": "basic"},
            },
            results=_tavily,
        ),
        Engine(
            name="brave",
            title="Brave",
            description="Its own index of the web, independent of Google and Bing. Needs a key.",
            needs="key",
            request=lambda question, key: {
                "method": "GET",
                "url": "https://api.search.brave.com/res/v1/web/search",
                "headers": {"X-Subscription-Token": key, "Accept": "application/json"},
                "params": {"q": question, "count": RESULTS, "result_filter": "web"},
            },
            results=_brave,
        ),
        Engine(
            name="exa",
            title="Exa",
            description="Finds pages by meaning, good for research. Needs a key.",
            needs="key",
            request=lambda question, key: {
                "method": "POST",
                "url": "https://api.exa.ai/search",
                "headers": {"x-api-key": key},
                "json": {"query": question, "numResults": RESULTS, "contents": {"text": {"maxCharacters": SNIPPET}}},
            },
            results=_exa,
        ),
        Engine(
            name="searxng",
            title="SearXNG",
            description="A search server you run yourself. It asks many engines and keeps nothing. Needs its address.",
            needs="address",
            request=lambda question, address: {
                "method": "GET",
                "url": f"{address.removesuffix('/search')}/search",
                "params": {"q": question, "format": "json"},
            },
            results=_searxng,
            refusals={
                403: "SearXNG does not give out its results as JSON. "
                "In its settings.yml, json has to be added under search.formats."
            },
        ),
        Engine(
            name="duckduckgo",
            title="DuckDuckGo",
            description="Works without a key, but refuses now and then.",
            needs=None,
            request=lambda question, _: {
                "method": "POST",
                "url": "https://html.duckduckgo.com/html/",
                "data": {"q": question},
            },
            results=_duckduckgo,
            refusals=dict.fromkeys((202, 403, 429), DUCKDUCKGO_REFUSES),
        ),
    )
}


# ---- pages ----


@dataclass(frozen=True, slots=True)
class Page:
    address: str  # after all redirects
    title: str
    text: str


async def read(runtime: Runtime, address: str) -> Page:
    """A page or document from the web as text. Raises Unavailable when there is none to read."""
    try:
        url = keys.web_address(address)
    except ValueError as error:
        raise Unavailable(str(error)) from error
    wanted = {"Accept": "text/markdown, text/html;q=0.9, */*;q=0.8"}
    response, body = await _fetch(runtime.web, runtime.web.build_request("GET", url, headers=wanted))
    if not response.is_success:
        raise Unavailable(_refusal(response.status_code))
    title, text = map(_visible, await _as_text(response, body))
    if not text.strip():
        raise Unavailable("This page has no text to read. It may need a browser that runs its scripts.")
    return Page(str(response.url), title, text)


def _refusal(status: int) -> str:
    match status:
        case 404 | 410:
            return "There is no page at this address."
        case 401 | 402 | 403 | 407 | 451:
            return f"The site does not show this page without signing in, or not to programs (HTTP {status})."
        case 429:
            return "The site gets too many requests at the moment. Try again later, or read another page."
        case _ if status >= 500:
            return f"The site has a problem of its own at the moment (HTTP {status})."
        case _:
            return f"The site did not give a page (HTTP {status})."


async def _as_text(response: httpx2.Response, body: bytes) -> tuple[str, str]:
    """Title and text. The title is empty where the format has none."""
    kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if not kind and re.match(rb"\s*<(!doctype html|html)", body, re.IGNORECASE):
        kind = "text/html"
    if kind in ("text/html", "application/xhtml+xml"):
        html = _storable(_decoded(body, response.charset_encoding))
        return await asyncio.to_thread(readable, html, str(response.url))
    if kind.startswith("text/") or kind.endswith(("json", "xml", "javascript")):
        return "", _storable(_decoded(body, response.charset_encoding))
    return "", await _document(body, _file_name(response.url, kind))


async def _document(body: bytes, name: str) -> str:
    from app.services import extract

    try:
        document = await extract.extract(body, name)
    except extract.Unreadable as error:
        raise Unavailable(str(error)) from error
    if document.pages:
        return "\n\n".join(f"[Page {number}]\n{text}" for number, text in enumerate(document.pages, start=1))
    return document.text


def _file_name(url: httpx2.URL, kind: str) -> str:
    """Many addresses of documents have no file ending. The type the site gives does."""
    name = url.path.rsplit("/", 1)[-1] or "document"
    ending = mimetypes.guess_extension(kind) or ""
    return name if ending == ".bin" or name.lower().endswith(ending) else name + ending


# What pages call their encoding, and what Python calls it. Codecs that are not for text are left out
# on purpose: decoding a large page as punycode takes hours.
_CHARSETS = ("utf", "iso", "windows", "cp", "gb", "big5", "euc", "shift", "koi8", "mac", "ibm", "latin", "ks_c", "tis")
_REALLY = {"iso8859-1": "cp1252", "gb2312": "gb18030", "gbk": "gb18030", "shift_jis": "cp932", "euc_kr": "cp949"}
_MARKS = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))
_META = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w.:-]+)""", re.IGNORECASE)


def _decoded(body: bytes, declared: str | None) -> str:
    """The way browsers do it: a mark at the start, then the header, then the page's own word, then a guess."""
    for mark, codec in _MARKS:
        if body.startswith(mark):
            return body.decode(codec, errors="replace")
    named = _META.search(body, 0, 4096)
    for name in (declared, named and named[1].decode(errors="replace")):
        if name and name.lower().startswith(_CHARSETS):
            try:
                codec = codecs.lookup(name).name
            except LookupError:
                continue
            return body.decode(_REALLY.get(codec, codec), errors="replace")
    try:
        return body.decode()
    except UnicodeDecodeError:
        return body.decode("cp1252", errors="replace")


# ---- HTML as text ----

_SPACES = re.compile(r"\s+")
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.IGNORECASE)
_SILENT = frozenset("script style template noscript svg nav select datalist iframe object canvas audio video".split())
_VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())
_HEADINGS = frozenset(("h1", "h2", "h3", "h4", "h5", "h6"))
_LISTS = frozenset(("ul", "ol", "menu"))
_APART = frozenset("p ul ol menu dl pre blockquote table figure hr".split()) | _HEADINGS  # a blank line around it
_BLOCKS = _APART | frozenset(
    "div section article header footer main aside address li dt dd tr form fieldset legend figcaption details summary "
    "caption center body".split()
)

_ROW, _CELL = ("thead", "tbody", "tfoot", "tr"), ("td", "th")
# A start tag also ends an element of the first kind, unless one of the second kind stands in between.
_ENDS = {
    **dict.fromkeys(_BLOCKS, (("p",), ("table", *_CELL))),
    "a": (("a",), ("table", *_CELL)),
    "li": (("li",), tuple(_LISTS)),
    **dict.fromkeys(("dt", "dd"), (("dt", "dd"), ("dl",))),
    **dict.fromkeys(_CELL, (_CELL, ("table", "tr"))),
    "tr": (("tr",), ("table",)),
    **dict.fromkeys(_ROW[:3], (_ROW[:3], ("table",))),
}
# An end tag counts only inside the same table, or inside the same cell.
_WALLS = {"table": (), **dict.fromkeys((*_ROW, *_CELL, "caption"), ("table",))}

DEEPEST = 200  # elements inside each other. Deeper ones are read as if their tags were not there.
LONGEST_TITLE = 300
LONGEST_LINK = 2_000
MOST_LINKS = 5_000


def readable(html: str, address: str) -> tuple[str, str]:
    """The title of a page, and what a reader would see of it, written like Markdown."""
    reader = _Reader(address)
    reader.feed(html)
    reader.close()
    return reader.title, reader.text


class _Writer:
    """Puts text together. A line end is only owed until more text comes, so none pile up."""

    def __init__(self, inline: bool):
        self.inline = inline  # in a link or a heading a new block is only a new word
        self.lists: list[int | None] = []  # the lists open here: the next number, None for dots
        self._pieces: list[str] = []
        self._owed = 0
        self._marker = ""

    @property
    def text(self) -> str:
        return "\n".join(line.rstrip() for line in "".join(self._pieces).strip(" \n").split("\n"))

    def end_line(self, lines: int) -> None:
        self._owed = max(self._owed, lines)

    def break_line(self) -> None:
        self._owed = min(self._owed + 1, 2)

    def begin_item(self) -> None:
        number = self.lists[-1] if self.lists else None
        self._marker = "- " if number is None else f"{number}. "
        if number is not None:
            self.lists[-1] = number + 1

    def end_item(self) -> None:
        self._marker = ""  # still there when the item was empty

    def words(self, data: str) -> None:
        """Text as it stands in the page, where any run of spaces and line ends is one space."""
        text = _SPACES.sub(" ", data)
        if self._owed or not self._pieces or self._pieces[-1].endswith(" "):
            text = text.removeprefix(" ")
        if text:
            self.put(text)

    def put(self, text: str) -> None:
        """Something that already looks the way it should."""
        if self.inline:
            self._pieces.append(" " if self._owed and self._pieces else "")
        elif self._owed or not self._pieces:
            self._pieces.append("\n" * self._owed if self._pieces else "")
            indent = "  " * min(len(self.lists), 9)
            self._pieces.append(indent[2:] + self._marker if self._marker else indent)
            self._marker = ""
        self._owed = 0
        self._pieces.append(text)


@dataclass(slots=True)
class _Element:
    name: str
    hidden: bool
    own: _Writer | None = None  # collects its text, for elements that are written as one piece
    target: str = ""  # where a link leads


class _Reader(HTMLParser):
    """Writes the text while the page is parsed. Real pages forget end tags, so none is relied on."""

    def __init__(self, address: str):
        super().__init__()
        self.title = ""
        self._address = self._base = address if len(address) <= LONGEST_LINK else ""
        self._open: list[_Element] = []
        self._names: Counter[str] = Counter()  # of what is open, so most tags need no look at the list
        self._writers = [_Writer(inline=False)]  # the page, then every link, heading and cell that is open
        self._rows: list[list[str]] = []
        self._code: list[str] | None = None  # the text of <pre>, where every space counts
        self._links = 0

    @property
    def text(self) -> str:
        return self._writers[0].text

    def close(self) -> None:
        super().close()
        while self._open:
            self._end_last()

    # ---- what the parser finds ----

    def handle_starttag(self, tag, attrs):
        self._end_nearest(*_ENDS.get(tag, ((), ())))
        if len(self._open) == DEEPEST:
            return
        attributes = {name: value or "" for name, value in attrs}
        element = _Element(tag, hidden=self._hidden or _is_hidden(tag, attributes))
        if not element.hidden:
            self._begin(element, attributes)
        if tag not in _VOID:
            self._open.append(element)
            self._names[tag] += 1

    def handle_endtag(self, tag):
        self._end_nearest((tag,), _WALLS.get(tag, ("table", *_CELL)))

    def handle_data(self, data):
        if self._hidden:
            return
        data = data.translate(_INVISIBLE)
        if self._code is not None:
            self._code.append(data)
        else:
            self._writers[-1].words(data)

    # ---- elements ----

    @property
    def _hidden(self) -> bool:
        return bool(self._open) and self._open[-1].hidden

    def _end_nearest(self, names: tuple[str, ...], walls: tuple[str, ...]) -> None:
        """Ends the nearest open element with such a name, and what inside it was never ended."""
        if not any(self._names[name] for name in names):
            return
        for element in reversed(self._open):
            if element.name in names:
                while self._end_last() is not element:
                    pass
                return
            if element.name in walls:
                return

    def _end_last(self) -> _Element:
        element = self._open.pop()
        self._names[element.name] -= 1
        self._finish(element)
        return element

    def _begin(self, element: _Element, attributes: dict[str, str]) -> None:
        here, tag = self._writers[-1], element.name
        if self._code is not None:
            if tag == "br":
                self._code.append("\n")
            return
        if tag in _BLOCKS:
            here.end_line(_line_ends(tag, here))
        match tag:
            case "br":
                here.break_line()
            case "base":
                self._base = self._target(attributes.get("href", "")) or self._base
            case "img" if alternative := _line(attributes.get("alt")):
                here.put(f"[picture: {alternative}]")
            case "math" if formula := _line(attributes.get("alttext")):
                here.put(f"${formula}$")
                element.hidden = True  # the same again, sign by sign
            case "ul" | "ol" | "menu":
                first = attributes.get("start", "")
                is_number = first.isdecimal() and len(first) < 10  # Python refuses to read endless ones
                here.lists.append(None if tag != "ol" else int(first) if is_number else 1)
            case "li":
                here.begin_item()
            case "pre":
                self._code = []
            case "tr":
                self._rows.append([])
            case "td" | "th":
                self._write_apart(element, inline=False)
            case "a" if target := self._target(attributes.get("href", "")):
                element.target = target
                self._write_apart(element, inline=True)
            case "title" | "code":
                self._write_apart(element, inline=True)
            case _ if tag in _HEADINGS and not here.inline:
                self._write_apart(element, inline=True)

    def _write_apart(self, element: _Element, inline: bool) -> None:
        element.own = _Writer(inline)
        self._writers.append(element.own)

    def _finish(self, element: _Element) -> None:
        if element.hidden:
            return
        tag = element.name
        if self._code is not None:
            self._finish_in_code(tag)
            return
        if element.own:
            self._writers.pop()
            self._write(element, element.own.text)
        elif tag in _LISTS:
            self._writers[-1].lists.pop()
        elif tag == "li":
            self._writers[-1].end_item()
        elif tag == "tr":
            self._write_row(self._rows.pop())
        if tag in _BLOCKS:
            self._writers[-1].end_line(_line_ends(tag, self._writers[-1]))

    def _finish_in_code(self, tag: str) -> None:
        if tag != "pre":
            if tag in _BLOCKS and self._code and not self._code[-1].endswith("\n"):
                self._code.append("\n")
            return
        code = "".join(self._code).strip("\n")
        self._code = None
        if code.strip():
            self._writers[-1].put(f"```\n{code}\n```")
            self._writers[-1].end_line(2)

    # ---- writing ----

    def _write(self, element: _Element, text: str) -> None:
        here, tag = self._writers[-1], element.name
        if tag in _CELL and self._rows:
            self._rows[-1].append(text)
        elif not text:
            return
        elif tag == "title":
            self.title = self.title or text[:LONGEST_TITLE]
        elif tag == "a":
            here.put(f"[{text}]({element.target})")
        elif tag == "code":
            here.put(f"`{text}`")
        elif tag in _HEADINGS:
            here.put(f"{'#' * int(tag[1])} {text}")
        else:
            here.put(text)

    def _write_row(self, cells: list[str]) -> None:
        here = self._writers[-1]
        if all(_fits_a_row(cell) for cell in cells):
            row = " | ".join(" ".join(cell.split()) for cell in cells)
            if any(cells):
                here.put(row)
            return
        for cell in filter(None, cells):
            here.put(cell)
            here.end_line(2)

    def _target(self, link: str) -> str:
        """The whole address a link leads to. Empty when it stays on this page or runs a script."""
        try:
            target = urljoin(self._base, link.strip())
            kind = urlsplit(target).scheme
        except ValueError:
            return ""
        here = urldefrag(target)[0] == urldefrag(self._address)[0]
        if not link or here or kind not in ("https", "http", "mailto", "tel") or len(target) > LONGEST_LINK:
            return ""
        self._links += 1
        return target if self._links <= MOST_LINKS else ""


def _is_hidden(tag: str, attributes: dict[str, str]) -> bool:
    if tag in ("html", "body"):  # hidden only until a script has run
        return False
    return (
        tag in _SILENT
        or "hidden" in attributes
        or attributes.get("aria-hidden") == "true"
        or attributes.get("role") == "navigation"
        or (tag == "dialog" and "open" not in attributes)
        or bool(_HIDDEN_STYLE.search(attributes.get("style", "")))
    )


def _line_ends(tag: str, writer: _Writer) -> int:
    """Two make a blank line. A list inside a list goes without."""
    return 2 if tag in _APART and not (tag in _LISTS and writer.lists) else 1


def _fits_a_row(cell: str) -> bool:
    """False for the cells of old pages that use a table to arrange everything on them."""
    return "\n\n" not in cell and "```" not in cell and ("\n" not in cell or len(cell) < 300)
