"""Finds out what a file is and gets the text out of it.

Files come from anywhere, so a broken or hostile one must cost nothing but itself. Whatever has a
format of its own is read in a short-lived Python process with limits and without any secrets. That
process runs this very file, which is why nothing here imports from the rest of Podium.
"""

import asyncio
import codecs
import contextlib
import io
import json
import logging
import os
import posixpath
import re
import sys
import traceback
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from html.parser import HTMLParser
from weakref import WeakKeyDictionary
from xml.etree import ElementTree

logger = logging.getLogger(__name__)

SECONDS = 60  # for one file
READERS = 3  # files read at the same time
MEMORY = 1024**3  # bytes one reader may use
MAX_UNPACKED = 500 * 1024 * 1024  # bytes of one part of an Office file
MAX_TEXT = 10_000_000  # characters. A book has about one million.
MAX_PAGES = 20_000  # each one becomes a passage at least, and a small file can claim to have a million
SMALL = 200_000  # bytes of plain text that are quicker read than handed over
LEFT_OUT = "\n[The rest of this file is left out, because it is longer than Podium reads.]"

EMPTY = "This file is empty."
DAMAGED = "This file is damaged and cannot be read. Open it in its own program, save it again and add the new copy."
LOCKED = "This file is protected with a password. Save a copy without the password and add that one."
OTHER_OFFICE = "Podium cannot read this kind of Office file. Save it as DOCX, XLSX or PPTX and add it again."
OTHER_PICTURE = "Models cannot see this kind of picture. Save it as PNG or JPEG and add it again."
TOO_LARGE = "This file is too large to be read. Split it into smaller files and add those."
TOO_SLOW = "Reading this file took too long, so Podium stopped. Split it into smaller files and add those."

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ODF = "application/vnd.oasis.opendocument."
ZIP = "application/zip"
EPUB = "application/epub+zip"
HTML = "text/html"
NOTEBOOK = "application/x-ipynb+json"
SVG = "image/svg+xml"
UNKNOWN = "application/octet-stream"

# An own table, because the one Python has differs between systems and calls TypeScript a video.
_TYPES = {
    "pdf": PDF, "docx": DOCX, "xlsx": XLSX, "pptx": PPTX, "odt": f"{ODF}text",
    "ods": f"{ODF}spreadsheet", "odp": f"{ODF}presentation",
    "doc": "application/msword", "xls": "application/vnd.ms-excel", "ppt": "application/vnd.ms-powerpoint",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp", "gif": "image/gif",
    "heic": "image/heic", "heif": "image/heif", "avif": "image/avif", "tif": "image/tiff", "tiff": "image/tiff",
    "bmp": "image/bmp", "ico": "image/x-icon", "svg": SVG,
    "html": HTML, "htm": HTML, "xhtml": HTML, "ipynb": NOTEBOOK, "md": "text/markdown", "markdown": "text/markdown",
    "csv": "text/csv", "tsv": "text/tab-separated-values", "css": "text/css", "js": "text/javascript",
    "mjs": "text/javascript", "py": "text/x-python", "json": "application/json", "xml": "application/xml",
    "yaml": "application/yaml", "yml": "application/yaml",
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "wav": "audio/wav", "ogg": "audio/ogg",
    "oga": "audio/ogg", "opus": "audio/ogg", "flac": "audio/flac", "weba": "audio/webm",
    "mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mov": "video/quicktime", "mkv": "video/x-matroska",
    "zip": ZIP, "epub": EPUB, "gz": "application/gzip",
}  # fmt: skip

# Types a file only gets when its content agrees, and how a person calls them.
_PROMISES = {
    PDF: "a PDF",
    DOCX: "a Word document",
    XLSX: "an Excel workbook",
    PPTX: "a PowerPoint presentation",
    f"{ODF}text": "an OpenDocument text",
    f"{ODF}spreadsheet": "an OpenDocument spreadsheet",
    f"{ODF}presentation": "an OpenDocument presentation",
    **dict.fromkeys(["image/png", "image/jpeg", "image/webp", "image/gif"], "a picture"),
}
_PICTURES = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF87a": "image/gif",
    b"GIF89a": "image/gif",
}
_ZIP_START = (b"PK\x03\x04", b"PK\x05\x06")
_OLD_OFFICE_START = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_UTF16_START = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
_NOT_IN_TEXT = bytes(set(range(32)) - set(b"\b\t\n\f\r\x1b"))
_ODF_TYPE = re.compile(re.escape(ODF) + "[a-z-]+")  # the file says it itself, and it goes into a header later
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


@dataclass(frozen=True, slots=True)
class Extracted:
    kind: str  # image, pdf, text, audio or other
    mime: str
    text: str  # empty when there is none, as in a picture. Pages are joined with a form feed
    pages: list[str] | None  # of a PDF, or the slides of a presentation


class Unreadable(Exception):
    """The message is a sentence for the person who added the file."""


class NoText(Unreadable):
    """A scan. Its pages are pictures, so a model that looks at PDFs can still read it."""

    def __init__(self, page_count: int):
        super().__init__("This PDF is a scan without text to search. A model that looks at PDFs can still read it.")
        self.page_count = page_count


def recognise(data: bytes, name: str) -> tuple[str, str]:
    """Kind and type of a file. Its content decides, and its name only where the content says nothing."""
    named = _type_of(name)
    for start, mime in _PICTURES.items():
        if data.startswith(start):
            return "image", mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", "image/webp"
    if _is_pdf(data, named):
        return "pdf", PDF
    if data.startswith(_ZIP_START):
        return "other", named if named == EPUB or named.startswith((ODF, "application/vnd.openxml")) else ZIP
    if _is_text(data):
        return "text", _type_of_text(data, named)
    if named.startswith("audio/"):
        return "audio", named
    return "other", UNKNOWN if named in _PROMISES else named


async def extract(data: bytes, name: str) -> Extracted:
    """What a file is and what it says. Raises Unreadable when it should have text but cannot be read."""
    if not data:
        raise Unreadable(EMPTY)
    kind, mime = recognise(data, name)
    if kind == "image":
        return Extracted(kind, mime, "", None)
    if kind == "pdf":
        return await _read_apart(data, mime)
    if data.startswith(_ZIP_START):
        found = await _read_apart(data, mime)
        if found.mime not in (ZIP, EPUB):
            return found
    if data.startswith(_OLD_OFFICE_START):
        _refuse_old_office(data, name)
    _refuse_false_name(name)
    if kind != "text":
        return Extracted(kind, mime, "", None)
    if mime in (HTML, NOTEBOOK):
        return await _read_apart(data, mime)
    if len(data) > SMALL:
        return await _read_apart(data[: 4 * MAX_TEXT + 4], mime)  # no letter takes more than 4 bytes
    return read(data, mime)


def _type_of(name: str) -> str:
    return _TYPES.get(name.lower().rpartition(".")[2], UNKNOWN)


def _type_of_text(data: bytes, named: str) -> str:
    if named.startswith("text/") or named in (NOTEBOOK, SVG, "application/json", "application/xml", "application/yaml"):
        return named
    start = data[:200].removeprefix(codecs.BOM_UTF8).lstrip().lower()
    return HTML if start.startswith((b"<!doctype html", b"<html")) else "text/plain"


def _is_pdf(data: bytes, named: str) -> bool:
    """Some programs write a few bytes of their own before the PDF starts."""
    if data.startswith(b"%PDF-"):
        return True
    return b"%PDF-" in data[:1024] and (named == PDF or not _is_text(data))


def _is_text(data: bytes) -> bool:
    start = data[:65_536]
    if start.startswith(_UTF16_START):
        return True
    strange = len(start) - len(start.translate(None, _NOT_IN_TEXT))
    return b"\0" not in start and strange <= 2 + len(start) // 50


def _refuse_old_office(data: bytes, name: str) -> None:
    """The container of DOC, XLS and PPT, which also wraps a new Office file that has a password."""
    if "EncryptedPackage".encode("utf-16-le") in data:
        raise Unreadable(LOCKED)
    if _type_of(name).startswith(("application/msword", "application/vnd.")):
        raise Unreadable(OTHER_OFFICE)


def _refuse_false_name(name: str) -> None:
    named = _type_of(name)
    if named in _PROMISES:
        message = f"This file is named like {_PROMISES[named]}, but it is not one. Check the file or download it again."
        raise Unreadable(message)
    if named.startswith("image/") and named != SVG:
        raise Unreadable(OTHER_PICTURE)


# ---- handing a file to a process of its own ----

# One for each event loop, because a semaphore belongs to the first loop that had to wait for it.
_turns: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = WeakKeyDictionary()


async def _read_apart(data: bytes, mime: str) -> Extracted:
    async with _turns.setdefault(asyncio.get_running_loop(), asyncio.Semaphore(READERS)):
        answer = await _ask_reader(data, mime)
    header, _, text = answer.partition(b"\n")
    if not header:
        raise Unreadable(DAMAGED)
    about = json.loads(header)
    if "scan" in about:
        raise NoText(about["scan"])
    if "refused" in about:
        raise Unreadable(about["refused"])
    text = text.decode()
    return Extracted(about["kind"], about["mime"], text, text.split("\f") if about["paged"] else None)


async def _ask_reader(data: bytes, mime: str) -> bytes:
    """Whatever the reader wrote. Nothing when it crashed."""
    # Programs that open foreign files do not get to see the keys Podium was started with.
    environment = {name: os.environ[name] for name in ("PATH", "SYSTEMROOT", "LD_LIBRARY_PATH") if name in os.environ}
    pipe = asyncio.subprocess.PIPE
    reader = await asyncio.create_subprocess_exec(
        sys.executable, "-I", __file__, mime, stdin=pipe, stdout=pipe, stderr=pipe, env=environment
    )
    try:
        async with asyncio.timeout(SECONDS):
            answer, errors = await reader.communicate(data)
    except TimeoutError:
        raise Unreadable(TOO_SLOW) from None
    finally:
        if reader.returncode is None:
            reader.kill()
            await reader.wait()
    if errors or reader.returncode:
        logger.info("A file could not be read (%s): %s", reader.returncode, errors.decode(errors="replace")[-2_000:])
    return answer


def _answer() -> None:
    """The other process: a file comes in, one line about it and its text go out."""
    _set_limits()
    text = ""
    try:
        found = read(sys.stdin.buffer.read(), sys.argv[1])
        about, text = {"kind": found.kind, "mime": found.mime, "paged": found.pages is not None}, found.text
    except NoText as scan:
        about = {"scan": scan.page_count}
    except Unreadable as refusal:
        about = {"refused": str(refusal)}
    except MemoryError:
        about = {"refused": TOO_LARGE}
    except Exception:
        traceback.print_exc()
        about = {"refused": DAMAGED}
    sys.stdout.buffer.write(json.dumps(about).encode() + b"\n" + text.encode(errors="ignore"))


def _set_limits() -> None:
    try:
        import resource
    except ImportError:  # Windows, where only the time limit holds
        return
    # Also ends a reader whose Podium was killed. macOS refuses the limit on memory.
    for what, limit in ((resource.RLIMIT_CPU, SECONDS), (resource.RLIMIT_AS, MEMORY)):
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(what, (limit, limit))


# ---- readers ----


def read(data: bytes, mime: str) -> Extracted:
    """Reads a file right here. Call `extract` instead: it does this in another process where that is safer."""
    if mime == PDF:
        return _read_pdf(data)
    if data.startswith(_ZIP_START):
        return _read_package(data)
    if mime == HTML:
        return _whole("text", mime, [_read_html(_decode(data))])
    if mime == NOTEBOOK:
        return _whole("text", mime, [_read_notebook(_decode(data))])
    return _whole("text", mime, [_decode(data)])


def _whole(kind: str, mime: str, pieces: Iterable[str]) -> Extracted:
    return Extracted(kind, mime, _clean("".join(_limited(pieces))), None)


def _paged(kind: str, mime: str, pages: Iterable[str]) -> Extracted:
    cleaned = [_clean(page).strip() for page in _limited(_first(pages))]
    return Extracted(kind, mime, "\f".join(cleaned), cleaned)


def _first(pages: Iterable[str]) -> Iterator[str]:
    for number, page in enumerate(pages):
        if number == MAX_PAGES:
            yield LEFT_OUT
            return
        yield page


def _limited(pieces: Iterable[str]) -> list[str]:
    """Stops where a file gets too long, so that even an endless one is finished soon."""
    kept, left = [], MAX_TEXT
    for piece in pieces:
        if len(piece) > left:
            kept.append(piece[:left] + LEFT_OUT)
            break
        kept.append(piece)
        left -= len(piece) + 1  # so that empty pages come to an end as well
    return kept


def _clean(text: str) -> str:
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def _decode(data: bytes) -> str:
    if data.startswith(_UTF16_START):
        return data.decode("utf-16", "replace")
    with contextlib.suppress(UnicodeDecodeError):
        return data.decode("utf-8-sig")
    text = data.decode("utf-8-sig", "replace")
    broken = text.count("\ufffd")
    foreign = len(text) - len(text.encode("ascii", "ignore"))
    # One letter cut in half does not make it a file from an old Windows. There, no letter would be right.
    return data.decode("cp1252", "replace") if broken * 2 > foreign else text


# ---- PDF ----


def _read_pdf(data: bytes) -> Extracted:
    import pypdfium2

    try:
        document = pypdfium2.PdfDocument(data)
    except pypdfium2.PdfiumError as error:
        raise Unreadable(LOCKED if error.err_code == 4 else DAMAGED) from None
    found = _paged("pdf", PDF, _pages_of(document))
    if not any(found.pages):
        raise NoText(len(document))
    return found


def _pages_of(document) -> Iterator[str]:
    import pypdfium2

    has_form = bool(document.get_formtype())
    if has_form:
        document.init_forms()
    for number in range(len(document)):
        try:
            if has_form:  # makes what people typed into the form a part of the page
                document[number].flatten()
            yield _without_divisions(document[number].get_textpage().get_text_bounded())
        except pypdfium2.PdfiumError:
            yield ""  # one broken page does not cost the others, nor their numbers


def _without_divisions(text: str) -> str:
    """PDFium marks a hyphen that ends a line. It goes where it only divides a word, and stays in names, numbers
    and words that have another one."""

    def joined(match: re.Match) -> str:
        before, after = match.groups()
        only_divides = before[-1:].islower() and after.islower() and "-" not in before
        return before + ("" if only_divides else "-") + after

    return re.sub(r"([\w-]{0,50})\x02(\w?)", joined, text)


# ---- web pages and notebooks ----

_UNSEEN = {"script", "style", "template", "noscript", "svg"}
_HEADINGS = {f"h{level}": "#" * level + " " for level in range(1, 7)}
_LINES_AROUND = dict.fromkeys(["div", "dt", "dd", "option", "figcaption", "caption"], 1) | dict.fromkeys(
    ["title", "p", "section", "article", "header", "footer", "main", "nav", "aside", "blockquote", "hr", "pre"]
    + ["ul", "ol", "dl", "table", "form", "figure", "details", *_HEADINGS],
    2,
)


class _WebPage(HTMLParser):
    """Collects what a person would read, with marks for headings, list items and table cells."""

    def __init__(self):
        super().__init__()
        self.text: list[str] = []
        self.unseen = 0  # how deep inside of something that is not shown
        self.verbatim = 0
        # What comes between the last words and the next ones.
        self.breaks = 0
        self.mark = ""
        self.space = False
        self.cells = 0  # begun in this table row
        self.row_has_words = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self.unseen += tag in _UNSEEN
        self.verbatim += tag == "pre"
        if tag in ("td", "th"):
            self._begin_cell()
        elif tag == "tr":
            self._begin_row()
        elif tag == "li":
            self._begin_line("- ")
        elif tag == "br":
            self.breaks = min(self.breaks + 1, 2)
        else:
            self._break(_LINES_AROUND.get(tag, 0))
            self.mark = self.mark or _HEADINGS.get(tag, "")

    def handle_endtag(self, tag: str) -> None:
        self.unseen = max(self.unseen - (tag in _UNSEEN), 0)
        self.verbatim = max(self.verbatim - (tag == "pre"), 0)
        if tag == "tr":
            self._begin_row()
        elif tag == "li" or tag in _HEADINGS:
            self._begin_line("")
        self._break(_LINES_AROUND.get(tag, 0))

    def handle_data(self, data: str) -> None:
        if self.unseen or not data:
            return
        words = data if self.verbatim else " ".join(data.split())
        if not words:
            self.space = True
            return
        space = not self.verbatim and (self.space or data[0].isspace())
        self.text.append(("\n" * self.breaks + self.mark or " " * space) + words)
        self.breaks, self.mark, self.space = 0, "", not self.verbatim and data[-1].isspace()
        self.row_has_words = True

    def _break(self, lines: int) -> None:
        """Not between a mark and its words: many pages put a paragraph into every list item and cell."""
        if not self.mark:
            self.breaks = max(self.breaks, lines)

    def _begin_line(self, mark: str) -> None:
        self.mark = ""
        self._break(1)
        self.mark = mark

    def _begin_row(self) -> None:
        self._begin_line("")
        self.cells, self.row_has_words = 0, False

    def _begin_cell(self) -> None:
        if self.cells:
            self.breaks = 0 if self.row_has_words else self.breaks
            self.mark += "\t"
        self.cells += 1


def _read_html(source: str) -> str:
    page = _WebPage()
    page.feed(source)
    page.close()
    text = re.sub(r"\n{3,}", "\n\n", "".join(page.text)).strip()
    return text or source  # the page of a program, where the code is all there is


def _read_notebook(source: str) -> str:
    try:
        notebook = json.loads(source)
        language = notebook.get("metadata", {}).get("language_info", {}).get("name", "")
        cells = [_cell_of_notebook(cell, language) for cell in notebook["cells"]]
    except (ValueError, KeyError, TypeError, AttributeError):
        return source
    return "\n\n".join(filter(None, cells))


def _cell_of_notebook(cell: dict, language: str) -> str:
    source = _lines(cell.get("source", "")).strip()
    if cell.get("cell_type") != "code" or not source:
        return source
    outputs = [_output(output).strip() for output in cell.get("outputs", [])]
    return "\n\n".join([f"```{language}\n{source}\n```", *(f"Output:\n{text}" for text in outputs if text)])


def _output(output: dict) -> str:
    if output.get("output_type") == "error":
        return f"{output.get('ename')}: {output.get('evalue')}"
    return _lines(output.get("text") or output.get("data", {}).get("text/plain", ""))


def _lines(value: str | list[str]) -> str:
    return value if isinstance(value, str) else "".join(value)


# ---- Office files: a zip archive with XML inside ----

_BLOCKS = {"p", "h", "tr", "table-row"}
_ROWS = {"tr", "table-row"}
_CELLS = {"tc", "table-cell"}
_SIGNS = {"tab": "\t", "br": "\n", "cr": "\n", "line-break": "\n", "s": " ", "noBreakHyphen": "-"}
# Second copies for old programs, deleted words, comments, settings, and fields such as the slide number.
_ASIDE = {"Fallback", "del", "moveFrom", "tracked-changes", "annotation", "note-citation", "pPr", "rPh", "fld"}


def _read_package(data: bytes) -> Extracted:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if "mimetype" in archive.namelist():
            mime = _open(archive, "mimetype").read(100).decode("ascii", "replace").strip()
            if _ODF_TYPE.fullmatch(mime):
                return _read_opendocument(archive, mime)
            return Extracted("other", EPUB, "", None)
        main = next(iter(_related(archive, "", "officeDocument")), "")
        if main.endswith(".bin"):
            raise Unreadable(OTHER_OFFICE)
        match main.partition("/")[0]:
            case "word":
                parts = [main, *_related(archive, main, "footnotes"), *_related(archive, main, "endnotes")]
                return _whole("other", DOCX, _joined(block for part in parts for block in _blocks(archive, part)))
            case "xl":
                return _whole("other", XLSX, _workbook(archive, main))
            case "ppt":
                return _paged("other", PPTX, _slides(archive, main))
    return Extracted("other", ZIP, "", None)


def _read_opendocument(archive: zipfile.ZipFile, mime: str) -> Extracted:
    if b"encryption-data" in _open(archive, "META-INF/manifest.xml").read():
        raise Unreadable(LOCKED)
    return _whole("other", mime, _joined(_blocks(archive, "content.xml", mixed=True)))


def _open(archive: zipfile.ZipFile, part: str) -> io.BufferedIOBase:
    """Python never unpacks more than the size that is checked here, whatever is really in there."""
    about = archive.getinfo(part)
    if about.flag_bits & 1:
        raise Unreadable(LOCKED)
    if about.file_size > MAX_UNPACKED:
        raise Unreadable(TOO_LARGE)
    return archive.open(about)


class _Finder:
    """Builds only the outermost elements with certain names, so a large part never stands in memory as a whole.
    Names lose their namespace, because every program has its own idea about those."""

    def __init__(self, names: set[str]):
        self.names = names
        self.found: list[ElementTree.Element] = []
        self.depth = 0

    def doctype(self, *_) -> None:
        raise Unreadable(DAMAGED)  # no Office program writes one, it could define words that grow without end

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        name = tag.rpartition("}")[2]
        if not self.depth and name not in self.names:
            return
        if not self.depth:
            self.builder = ElementTree.TreeBuilder()
        self.builder.start(name, attributes)
        self.depth += 1

    def data(self, text: str) -> None:
        if self.depth:
            self.builder.data(text)

    def end(self, tag: str) -> None:
        if not self.depth:
            return
        self.builder.end(tag.rpartition("}")[2])
        self.depth -= 1
        if not self.depth:
            self.found.append(self.builder.close())


def _elements(archive: zipfile.ZipFile, part: str, names: set[str]) -> Iterator[ElementTree.Element]:
    finder = _Finder(names)
    parser = ElementTree.XMLParser(target=finder)
    with _open(archive, part) as file:
        while data := file.read(65_536):
            parser.feed(data)
            yield from finder.found
            finder.found.clear()
    parser.close()  # reads what the parser still held back, and complains when the end is missing
    yield from finder.found


def _targets(archive: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """What a part refers to: by id, the kind of relation and the path of the other part."""
    folder, name = posixpath.split(part)
    relations = posixpath.join(folder, "_rels", f"{name}.rels")
    if relations not in archive.namelist():
        return {}
    found = {}
    for relation in _elements(archive, relations, {"Relationship"}):
        path = posixpath.normpath(posixpath.join("/", folder, relation.get("Target", ""))).lstrip("/")
        found[relation.get("Id")] = (posixpath.basename(relation.get("Type", "")), path)
    return found


def _related(archive: zipfile.ZipFile, part: str, kind: str) -> list[str]:
    return [path for found, path in _targets(archive, part).values() if found == kind]


def _target_of(element: ElementTree.Element, targets: dict[str, tuple[str, str]]) -> str:
    """Follows r:id. Slides have a second id without a namespace that leads nowhere."""
    return next(targets[value][1] for key, value in element.items() if key.endswith("}id"))


def _words(element: ElementTree.Element, mixed: bool = False) -> Iterator[str]:
    """What is written in an element. Microsoft keeps text only in "t", OpenDocument (mixed) everywhere."""
    if mixed or element.tag == "t":
        yield element.text or ""
    for child in element:
        if child.tag in _SIGNS:
            yield _SIGNS[child.tag]
        elif child.tag == "note":
            yield f" [{''.join(_words(child, mixed)).strip()}]"
        elif child.tag not in _ASIDE:
            yield from _words(child, mixed)
            yield "\n" * (child.tag == "p")
        if mixed:
            yield child.tail or ""


def _blocks(archive: zipfile.ZipFile, part: str, mixed: bool = False) -> Iterator[tuple[bool, str]]:
    """Each paragraph and each table row with something in it, and whether it is a row."""
    for block in _elements(archive, part, _BLOCKS | _ASIDE):
        if block.tag in _ROWS:
            cells = [" ".join("".join(_words(cell, mixed)).split()) for cell in _outermost(block, _CELLS)]
            text = "\t".join(cells).rstrip()
        elif block.tag in _BLOCKS:
            text = "".join(_words(block, mixed)).strip("\n").rstrip()  # spaces at the start may indent code
        else:
            continue
        if text:
            yield block.tag in _ROWS, text


def _outermost(element: ElementTree.Element, names: set[str]) -> Iterator[ElementTree.Element]:
    for child in element:
        if child.tag in names:
            yield child
        else:
            yield from _outermost(child, names)


def _joined(blocks: Iterable[tuple[bool, str]]) -> Iterator[str]:
    """Paragraphs with an empty line between them, the rows of a table without."""
    after_row = None
    for is_row, text in blocks:
        if after_row is not None:
            yield "\n" if is_row and after_row else "\n\n"
        yield text
        after_row = is_row


def _slides(archive: zipfile.ZipFile, main: str) -> Iterator[str]:
    targets = _targets(archive, main)
    for slide in _elements(archive, main, {"sldId"}):
        part = _target_of(slide, targets)
        lines = [text for _, text in _blocks(archive, part)]
        notes = [text for path in _related(archive, part, "notesSlide") for _, text in _blocks(archive, path)]
        yield "\n".join([*lines, *(["\nNotes:"] if notes else []), *notes])


# ---- workbooks ----

_NO_FORMAT = re.compile(r'"[^"]*"|\\.|_.|\*.|\[(?![hms])[^]]*]')  # text, colours and currencies inside a format


@dataclass(slots=True)
class _Workbook:
    strings: list[str]
    formats: list[str]  # by cell style. Only the format tells a date from a number.
    first_day: datetime


def _workbook(archive: zipfile.ZipFile, main: str) -> Iterator[str]:
    """Every sheet as a table with tabs between the cells."""
    strings = [
        "".join(_words(text))
        for part in _related(archive, main, "sharedStrings")
        for text in _elements(archive, part, {"si"})
    ]
    formats = [code for part in _related(archive, main, "styles") for code in _formats(archive, part)]
    about = _Workbook(strings, formats, datetime(1899, 12, 30))
    targets = _targets(archive, main)
    begin = "# "
    for element in _elements(archive, main, {"workbookPr", "sheet"}):
        if element.tag == "sheet":
            yield f"{begin}{element.get('name')}"
            yield from _rows(archive, _target_of(element, targets), about)
            begin = "\n\n# "
        elif element.get("date1904") in ("1", "true"):
            about.first_day = datetime(1904, 1, 1)


def _formats(archive: zipfile.ZipFile, part: str) -> list[str]:
    codes = dict.fromkeys([*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)], "d") | {46: "[h]"}
    formats = []
    for element in _elements(archive, part, {"numFmt", "cellXfs"}):
        if element.tag == "numFmt":
            codes[int(element.get("numFmtId"))] = _NO_FORMAT.sub("", element.get("formatCode", "").lower())
        else:
            formats = [codes.get(int(style.get("numFmtId", 0)), "") for style in element]
    return formats


def _rows(archive: zipfile.ZipFile, part: str, workbook: _Workbook) -> Iterator[str]:
    last = 0
    for row in _elements(archive, part, {"row"}):
        cells: list[str] = []
        for index, cell in enumerate(row):
            if text := " ".join(_value(cell, workbook).split()):
                cells += [""] * (_column(cell.get("r"), index) - len(cells))
                cells.append(text)
        if cells:
            number = int(row.get("r", last + 1))
            yield ("\n\n" if last and number > last + 1 else "\n") + "\t".join(cells)
            last = number


def _column(reference: str | None, index: int) -> int:
    """BC12 is in column 54, counted from 0."""
    if not reference:
        return index
    column = 0
    for letter in reference.rstrip("0123456789"):
        column = column * 26 + ord(letter) - ord("A") + 1
    return column - 1


def _value(cell: ElementTree.Element, workbook: _Workbook) -> str:
    value = cell.findtext("v") or ""
    match cell.get("t"):
        case "s":
            return workbook.strings[int(value)]
        case "inlineStr":
            return "".join(_words(cell))
        case "b":
            return "TRUE" if value == "1" else "FALSE"
        case None | "n" if value:
            style = int(cell.get("s", 0))
            return _number(value, workbook.formats[style] if style < len(workbook.formats) else "", workbook.first_day)
    formula = cell.findtext("f")
    return value or (f"={formula}" if formula else "")


def _number(value: str, code: str, first_day: datetime) -> str:
    """A date or time where the format asks for one, else the number without the noise after 15 digits."""
    number = float(value)
    if re.search("[ymdhs]", code) and 0 <= number < 2_958_466:  # the last day of the year 9999
        seconds = round(number * 86_400)
        if "[" in code or number < 1:
            return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"
        moment = first_day + timedelta(seconds=seconds)
        return f"{moment:%Y-%m-%d}" if number.is_integer() else f"{moment:%Y-%m-%d %H:%M:%S}"
    return f"{number:.15g}"


if __name__ == "__main__":
    _answer()
