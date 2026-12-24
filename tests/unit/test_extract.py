"""Telling files apart and getting the text out of them, also out of broken and hostile ones."""

import asyncio
import codecs
import io
import json
import os
import struct
import sys
import zipfile

import pytest

from app.services import extract as module
from app.services.extract import Extracted, NoText, Unreadable, extract, recognise

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
OLD_OFFICE_START = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 500
ODT = "application/vnd.oasis.opendocument.text"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WORD = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
SHEET = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
SLIDE = 'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
DRAWING = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


# ---- small real files ----


def pdf(*pages: str, form: str = "", trailer: str = "") -> bytes:
    """One line of text on each page. An empty page has only a black square, like a scan."""
    first = 7
    numbers = [first + 2 * index for index in range(len(pages))]
    field = "/Annots [5 0 R]" if form else ""
    objects = {
        1: f"<< /Type /Catalog /Pages 2 0 R {'/AcroForm << /Fields [5 0 R] >>' if form else ''} >>",
        2: f"<< /Type /Pages /Kids [{' '.join(f'{number} 0 R' for number in numbers)}] /Count {len(pages)} >>",
        3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: "<< /Font << /F1 3 0 R >> >>",
        5: "<< /Type /Annot /Subtype /Widget /FT /Tx /T (name) /Rect [72 600 300 620] /AP << /N 6 0 R >> >>",
        6: _stream(f"BT /F1 12 Tf 2 5 Td ({form}) Tj ET", "/Type /XObject /Subtype /Form /BBox [0 0 228 20] "),
    }
    for number, page in zip(numbers, pages, strict=True):
        lines = " T* ".join(f"({line}) Tj" for line in page.split("\n"))
        drawn = f"BT /F1 12 Tf 14 TL 72 720 Td {lines} ET" if page else "100 100 300 300 re f"
        objects[number] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources 4 0 R {field} "
            f"/Contents {number + 1} 0 R >>"
        )
        objects[number + 1] = _stream(drawn)
    data, offsets = b"%PDF-1.7\n", []
    for number, content in sorted(objects.items()):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{content}\nendobj\n".encode("latin-1")
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    end = f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n{table}trailer\n"
    end += f"<< /Size {len(offsets) + 1} /Root 1 0 R {trailer} >>\nstartxref\n{len(data)}\n%%EOF\n"
    return data + end.encode()


def _stream(content: str, about: str = "") -> str:
    return f"<< {about}/Resources 4 0 R /Length {len(content)} >>\nstream\n{content}\nendstream"


def package(parts: dict[str, str]) -> bytes:
    """A zip file, which is what every Office document is."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def relations(**targets: str) -> str:
    """Ids and targets. The word before the first underscore of an id is the kind of relation."""
    links = "".join(
        f'<Relationship Id="{id}" Type="{OFFICE}/{id.split("_")[0]}" Target="{target}"/>'
        for id, target in targets.items()
    )
    return (
        f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{links}</Relationships>'
    )


def docx(body: str, notes: str = "") -> bytes:
    return package(
        {
            "_rels/.rels": relations(officeDocument="word/document.xml"),
            "word/document.xml": f"<w:document {WORD}><w:body>{body}</w:body></w:document>",
            "word/_rels/document.xml.rels": relations(footnotes="footnotes.xml"),
            "word/footnotes.xml": f"<w:footnotes {WORD}>{notes}</w:footnotes>",
        }
    )


def paragraph(text: str) -> str:
    return f"<w:p><w:pPr><w:tabs><w:tab/></w:tabs></w:pPr><w:r><w:t>{text}</w:t></w:r></w:p>"


def xlsx(*sheets: tuple[str, str], shared: tuple[str, ...] = (), styles: str = "") -> bytes:
    """Sheets are written in reverse, so only the workbook knows their order."""
    listed = "".join(
        f'<sheet name="{name}" sheetId="{index}" r:id="worksheet_{index}"/>' for index, (name, _) in enumerate(sheets)
    )
    parts = {
        "_rels/.rels": relations(officeDocument="xl/workbook.xml"),
        "xl/workbook.xml": f'<workbook {SHEET} xmlns:r="{OFFICE}"><sheets>{listed}</sheets></workbook>',
        "xl/_rels/workbook.xml.rels": relations(
            sharedStrings="sharedStrings.xml",
            styles="/xl/styles.xml",
            **{f"worksheet_{index}": f"worksheets/sheet{index}.xml" for index in range(len(sheets))},
        ),
        "xl/sharedStrings.xml": f"<sst {SHEET}>{''.join(f'<si>{text}</si>' for text in shared)}</sst>",
        "xl/styles.xml": f"<styleSheet {SHEET}>{styles}</styleSheet>",
    }
    for index, (_, rows) in reversed(list(enumerate(sheets))):
        parts[f"xl/worksheets/sheet{index}.xml"] = f"<worksheet {SHEET}><sheetData>{rows}</sheetData></worksheet>"
    return package(parts)


def pptx(*slides: str, notes: str = "") -> bytes:
    """The first slide is stored as the last file, as happens after slides were moved."""
    count = len(slides)
    ids = "".join(f'<p:sldId id="{index}" r:id="slide_{index}"/>' for index in range(count))
    parts = {
        "_rels/.rels": relations(officeDocument="ppt/presentation.xml"),
        "ppt/presentation.xml": (
            f'<p:presentation {SLIDE} xmlns:r="{OFFICE}"><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>'
        ),
        "ppt/_rels/presentation.xml.rels": relations(
            **{f"slide_{index}": f"slides/slide{count - index}.xml" for index in range(count)}
        ),
        f"ppt/slides/_rels/slide{count}.xml.rels": relations(notesSlide="../notesSlides/notes1.xml"),
        "ppt/notesSlides/notes1.xml": f"<p:notes {SLIDE} {DRAWING}><a:p><a:r><a:t>{notes}</a:t></a:r></a:p></p:notes>",
    }
    for index, content in enumerate(slides):
        parts[f"ppt/slides/slide{count - index}.xml"] = f"<p:sld {SLIDE} {DRAWING}>{content}</p:sld>"
    return package(parts)


def odt(content: str, manifest: str = "") -> bytes:
    return package({"mimetype": ODT, "META-INF/manifest.xml": manifest, "content.xml": content})


def changed_entry(data: bytes, offset: int, value: bytes) -> bytes:
    """The archive with something else written about its main part in the table at its end."""
    place = data.rindex(b"word/document.xml") - 46 + offset
    return data[:place] + value + data[place + len(value) :]


async def refused(data: bytes, name: str) -> str:
    with pytest.raises(Unreadable) as refusal:
        await extract(data, name)
    return str(refusal.value)


# ---- what kind of file it is ----


@pytest.mark.parametrize(
    ("start", "mime"),
    [
        (PNG, "image/png"),
        (b"\xff\xd8\xff\xe0", "image/jpeg"),
        (b"GIF89a", "image/gif"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
    ],
)
async def test_a_picture_is_recognised_whatever_its_name_says(start, mime):
    data = start + b"\x00\x01\x02" * 10
    assert recognise(data, "notes.txt") == ("image", mime)
    assert await extract(data, "notes.txt") == Extracted("image", mime, "", None)


def test_code_is_text_even_where_its_name_is_also_used_for_video():
    assert recognise(b"export const answer: number = 42;\n", "answer.ts") == ("text", "text/plain")


def test_a_program_that_mentions_pdf_is_not_a_pdf():
    assert recognise(b'if data.startswith(b"%PDF-"):\n    pass\n', "check.py") == ("text", "text/x-python")


def test_a_pdf_may_start_with_a_few_other_bytes():
    assert recognise(b"\x00\x01junk\n" + pdf("Hi"), "a.pdf") == ("pdf", "application/pdf")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("song.mp3", ("audio", "audio/mpeg")),
        ("voice.m4a", ("audio", "audio/mp4")),
        ("film.mp4", ("other", "video/mp4")),
        ("program", ("other", "application/octet-stream")),
    ],
)
async def test_the_name_decides_where_the_content_says_nothing(name, expected):
    data = bytes(range(256)) * 10
    assert recognise(data, name) == expected
    assert await extract(data, name) == Extracted(*expected, "", None)


async def test_a_picture_made_of_code_counts_as_text():
    source = '<svg xmlns="http://www.w3.org/2000/svg"><text>Hello</text></svg>'
    assert await extract(source.encode(), "logo.svg") == Extracted("text", "image/svg+xml", source, None)


async def test_an_archive_is_kept_without_text():
    assert await extract(package({"a.txt": "hello"}), "backup.zip") == Extracted("other", "application/zip", "", None)


# ---- text and code ----


@pytest.mark.parametrize(
    "data",
    [
        "Grüße, 東京".encode(),
        codecs.BOM_UTF8 + "Grüße, 東京".encode(),
        "Grüße, 東京".encode("utf-16"),
        codecs.BOM_UTF16_BE + "Grüße, 東京".encode("utf-16-be"),
    ],
)
async def test_the_encoding_of_a_text_is_found_out(data):
    assert (await extract(data, "note.txt")).text == "Grüße, 東京"


async def test_old_windows_text_is_read_with_its_quotes_and_umlauts():
    text = "“Grüße” – 5 €"
    assert (await extract(text.encode("cp1252"), "alt.txt")).text == text


async def test_a_text_that_was_cut_in_the_middle_of_a_letter_keeps_all_others():
    data = "äöü and ß".encode()
    assert (await extract(data[:-1], "log.txt")).text == "äöü and \ufffd"


async def test_line_ends_become_the_same_and_control_characters_go():
    assert (await extract(b"one\r\ntwo\rthree\x07 \x1b[0m four", "old.txt")).text == "one\ntwo\nthree [0m four"


async def test_a_table_stays_as_it_is():
    data = b"Date;Amount\n2026-01-31;12,50\n"
    assert await extract(data, "bank.csv") == Extracted("text", "text/csv", data.decode(), None)


async def test_a_large_text_is_read_whole():
    text = "A line of text.\n" * 100_000
    assert (await extract(text.encode(), "large.log")).text == text


async def test_an_endless_text_is_cut_and_says_so(monkeypatch):
    monkeypatch.setattr(module, "MAX_TEXT", 1_000)
    text = (await extract(b"word " * 1_000, "endless.txt")).text
    assert text.startswith("word word")
    assert text.endswith(module.LEFT_OUT)
    assert len(text) < 1_200


# ---- web pages and notebooks ----


async def test_a_web_page_becomes_the_text_a_person_reads():
    page = b"""<!DOCTYPE html><html><head><title>Tea &amp; cake</title><style>p {color: red}</style>
    <script>track("me")</script></head><body><h2>Menu</h2><p>Fresh   every
    day.<br>Really.</p><ul><li>Scones<li>Buns</ul><table><tr><th>Item<th>Price</tr>
    <tr><td>Tea</td><td>3 &euro;</td></tr></table><pre>a  b
  c</pre><svg><text>icon</text></svg></body></html>"""
    found = await extract(page, "page.html")
    assert (found.kind, found.mime) == ("text", "text/html")
    assert found.text.split("\n") == [
        "Tea & cake",
        "",
        "## Menu",
        "",
        "Fresh every day.",
        "Really.",
        "",
        "- Scones",
        "- Buns",
        "",
        "Item\tPrice",
        "Tea\t3 €",
        "",
        "a  b",
        "  c",
    ]


async def test_a_page_without_a_name_ending_is_recognised_as_a_web_page():
    assert (await extract(b"\n<!doctype html><p>Hello", "download")).text == "Hello"


async def test_a_page_that_only_starts_a_program_is_shown_as_code():
    source = '<!doctype html><div id="root"></div><script src="/main.js"></script>'
    assert (await extract(source.encode(), "index.html")).text == source


async def test_a_notebook_becomes_its_notes_code_and_results():
    cells = [
        {"cell_type": "markdown", "source": ["# Plan\n", "Add numbers."]},
        {
            "cell_type": "code",
            "source": "1 + 1",
            "outputs": [
                {"output_type": "stream", "text": ["working\n"]},
                {"output_type": "execute_result", "data": {"text/plain": ["2"], "image/png": "iVBORw0"}},
                {"output_type": "error", "ename": "ValueError", "evalue": "too small"},
            ],
        },
    ]
    notebook = {"nbformat": 4, "metadata": {"language_info": {"name": "python"}}, "cells": cells}
    found = await extract(json.dumps(notebook).encode(), "plan.ipynb")
    assert found.text == (
        "# Plan\nAdd numbers.\n\n```python\n1 + 1\n```\n\n"
        "Output:\nworking\n\nOutput:\n2\n\nOutput:\nValueError: too small"
    )


async def test_a_notebook_that_is_not_one_is_shown_as_it_is():
    assert (await extract(b'{"cells": 5}', "odd.ipynb")).text == '{"cells": 5}'


# ---- PDFs ----


async def test_a_pdf_gives_its_text_page_by_page():
    found = await extract(pdf("First page", "Second page"), "letter")
    assert found == Extracted("pdf", "application/pdf", "First page\fSecond page", ["First page", "Second page"])


async def test_words_divided_at_the_end_of_a_line_are_whole_again():
    found = await extract(pdf("an inter-\nnational state-of-the-\nart plan"), "a.pdf")
    assert found.text == "an international state-of-the-art plan"


async def test_what_was_typed_into_a_form_is_part_of_the_text():
    assert "Filled in by hand" in (await extract(pdf("Name:", form="Filled in by hand"), "form.pdf")).text


async def test_a_scan_says_that_it_has_no_text_and_how_many_pages():
    with pytest.raises(NoText) as scan:
        await extract(pdf("", "", ""), "scan.pdf")
    assert scan.value.page_count == 3
    assert "scan" in str(scan.value)


async def test_an_empty_page_between_others_keeps_the_page_numbers_right():
    assert (await extract(pdf("One", "", "Three"), "a.pdf")).pages == ["One", "", "Three"]


async def test_of_a_file_with_very_many_pages_only_the_first_are_read(monkeypatch):
    monkeypatch.setattr(module, "MAX_PAGES", 2)
    found = module.read(pdf("One", "Two", "Three", "Four"), module.PDF)
    assert found.pages == ["One", "Two", module.LEFT_OUT.strip()]


async def test_a_locked_pdf_asks_for_a_copy_without_the_password():
    lock = "/Encrypt << /Filter /Standard /V 1 /R 2 /P -4 /O <{0}> /U <{0}> >> /ID [<00> <00>]".format("41" * 32)
    assert "password" in await refused(pdf("Secret", trailer=lock), "locked.pdf")


async def test_a_damaged_pdf_says_so():
    assert "damaged" in await refused(b"%PDF-1.7\n" + b"nothing of use" * 50, "broken.pdf")


# ---- Office files ----


async def test_a_word_document_gives_its_paragraphs_tables_and_footnotes():
    table = (
        f"<w:tbl><w:tr><w:tc>{paragraph('Item')}</w:tc><w:tc>{paragraph('Price')}</w:tc></w:tr>"
        f"<w:tr><w:tc>{paragraph('Green')}{paragraph('tea')}</w:tc><w:tc>{paragraph('3')}</w:tc></w:tr></w:tbl>"
    )
    body = paragraph("Contract") + "<w:p><w:r><w:t>One</w:t><w:tab/><w:t>two</w:t><w:br/><w:t>three</w:t></w:r></w:p>"
    found = await extract(docx(body + table + paragraph("The end."), notes=paragraph("A footnote.")), "contract.docx")
    assert found.kind == "other"
    assert found.mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    assert found.pages is None
    assert found.text == "Contract\n\nOne\ttwo\nthree\n\nItem\tPrice\nGreen tea\t3\n\nThe end.\n\nA footnote."


async def test_what_follows_something_very_long_is_not_lost():
    last = paragraph("Last.").replace("<w:p>", f'<w:p w:x="{"y" * 300_000}">', 1)
    assert (await extract(docx(paragraph("First.") + last), "long.docx")).text == "First.\n\nLast."


async def test_spaces_that_indent_a_line_of_code_are_kept():
    assert (await extract(docx(paragraph("if a:") + paragraph("    b()")), "code.docx")).text == "if a:\n\n    b()"


async def test_deleted_words_and_second_copies_are_not_in_the_text():
    body = (
        "<w:p><w:del><w:r><w:delText>old </w:delText></w:r></w:del><w:ins><w:r><w:t>new </w:t></w:r></w:ins>"
        "<w:moveFrom><w:r><w:t>moved away </w:t></w:r></w:moveFrom>"
        '<mc:AlternateContent xmlns:mc="mc"><mc:Choice><w:r><w:t>box</w:t></w:r></mc:Choice>'
        "<mc:Fallback><w:r><w:t>box</w:t></w:r></mc:Fallback></mc:AlternateContent></w:p>"
    )
    assert (await extract(docx(body), "changed.docx")).text == "new box"


async def test_a_workbook_gives_each_sheet_as_a_table():
    rows = (
        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c>'
        '<c r="D1" t="inlineStr"><is><t>Paid</t></is></c></row>'
        '<row r="2"><c r="A2" s="1"><v>46053</v></c><c r="B2"><v>12.300000000000001</v></c>'
        '<c r="D2" t="b"><v>1</v></c></row>'
        '<row r="3"><c r="A3" s="1"><v>46053.75</v></c><c r="B3"><f>SUM(B1:B2)</f></c>'
        '<c r="D3" t="e"><v>#N/A</v></c></row>'
        '<row r="4"><c r="A4" s="2"><v>0.5</v></c><c r="B4" s="3"><v>1.5</v></c>'
        '<c r="C4" t="str"><f>A1</f><v>two\nlines</v></c></row>'
    )
    styles = (
        '<numFmts><numFmt numFmtId="164" formatCode="hh:mm &quot;Uhr&quot;"/>'
        '<numFmt numFmtId="165" formatCode="[h]:mm"/></numFmts>'
        '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="165"/></cellXfs>'
    )
    shared = ("<t>Day</t>", "<r><t>Amo</t></r><r><t>unt</t></r><rPh><t>sound</t></rPh>")
    found = await extract(xlsx(("Costs", rows), ("Empty", ""), shared=shared, styles=styles), "costs.xlsx")
    assert found.mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert found.text.split("\n") == [
        "# Costs",
        "Day\tAmount\t\tPaid",
        "2026-01-31\t12.3\t\tTRUE",
        "2026-01-31 18:00:00\t=SUM(B1:B2)\t\t#N/A",
        "12:00:00\t36:00:00\ttwo lines",
        "",
        "# Empty",
    ]


async def test_a_presentation_gives_one_page_for_each_slide_in_its_order():
    field = "<a:p><a:fld><a:t>7</a:t></a:fld></a:p>"
    slides = (f"<a:p><a:r><a:t>Welcome</a:t></a:r></a:p>{field}", "<a:p><a:r><a:t>Second</a:t></a:r></a:p>")
    found = await extract(pptx(*slides, notes="Smile."), "talk.pptx")
    assert found.pages == ["Welcome\n\nNotes:\nSmile.", "Second"]
    assert found.mime == "application/vnd.openxmlformats-officedocument.presentationml.presentation"


async def test_an_opendocument_text_gives_its_paragraphs():
    content = (
        '<o:document-content xmlns:o="office" xmlns:text="text" xmlns:table="table"><text:tracked-changes><text:p>gone'
        "</text:p></text:tracked-changes><text:h>Title</text:h><text:p>One<text:tab/><text:span>two</text:span>"
        "<text:s/>three</text:p><table:table-row><table:table-cell><text:p>a</text:p></table:table-cell>"
        "<table:table-cell><text:p>b</text:p></table:table-cell></table:table-row></o:document-content>"
    )
    found = await extract(odt(content), "letter.odt")
    assert found == Extracted("other", ODT, "Title\n\nOne\ttwo three\n\na\tb", None)


@pytest.mark.parametrize("said", ["text\r\nSet-Cookie: a=b", "text\0", "Größe", ""])
async def test_an_opendocument_file_cannot_name_just_any_type(said):
    """The type goes into a header when the file is shown, and into a database that takes no zero bytes."""
    data = package({"mimetype": f"{module.ODF}{said}", "META-INF/manifest.xml": "", "content.xml": "<a/>"})
    assert "not one" in await refused(data, "letter.odt")
    assert (await extract(data, "letter.zip")).mime == module.ZIP


async def test_a_locked_opendocument_text_asks_for_a_copy_without_the_password():
    data = odt("not xml", manifest="<file-entry><encryption-data/></file-entry>")
    assert "password" in await refused(data, "letter.odt")


async def test_an_old_word_file_asks_for_a_new_format():
    assert "DOCX" in await refused(OLD_OFFICE_START, "letter.doc")


async def test_a_locked_word_document_asks_for_a_copy_without_the_password():
    locked = OLD_OFFICE_START + "EncryptedPackage".encode("utf-16-le")
    assert "password" in await refused(locked, "letter.docx")


async def test_a_locked_archive_part_asks_for_a_copy_without_the_password():
    data = changed_entry(docx(paragraph("Hello")), offset=8, value=b"\x01\x00")
    assert "password" in await refused(data, "letter.docx")


# ---- files that are not what they seem ----


@pytest.mark.parametrize(
    ("data", "name", "expected"),
    [
        (b"<html><body>Please sign in</body></html>", "invoice.pdf", "named like a PDF"),
        (bytes(range(256)) * 4, "photo.jpg", "named like a picture"),
        (package({"a.txt": "hello"}), "report.docx", "named like a Word document"),
        (bytes(range(256)) * 4, "photo.heic", "kind of picture"),
        (b"", "nothing.txt", "empty"),
    ],
)
async def test_a_file_that_is_not_what_its_name_says_is_refused_with_a_reason(data, name, expected):
    assert expected in await refused(data, name)


async def test_a_file_under_a_wrong_name_is_read_where_podium_knows_what_it_is():
    assert (await extract(pdf("Hello"), "scan.png")).text == "Hello"


async def test_a_part_that_is_far_too_large_when_unpacked_is_not_opened():
    data = changed_entry(docx(paragraph("Hello")), offset=24, value=struct.pack("<L", module.MAX_UNPACKED + 1))
    assert "too large" in await refused(data, "bomb.docx")


async def test_a_part_that_is_larger_than_it_claims_is_not_unpacked():
    data = changed_entry(docx(paragraph("Hello")), offset=24, value=struct.pack("<L", 60))
    assert "damaged" in await refused(data, "liar.docx")


async def test_an_office_file_that_defines_its_own_words_is_not_read():
    bomb = (
        '<!DOCTYPE x [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;&a;">]>' + f"<w:document {WORD}><w:t>&b;</w:t></w:document>"
    )
    parts = {"_rels/.rels": relations(officeDocument="word/document.xml"), "word/document.xml": bomb}
    assert "damaged" in await refused(package(parts), "laughs.docx")


@pytest.mark.parametrize("missing", ["word/document.xml", "_rels/.rels"])
async def test_an_office_file_with_missing_parts_does_not_crash_the_reader(missing):
    parts = {"_rels/.rels": relations(officeDocument="word/document.xml"), "word/document.xml": "<w:p"}
    del parts[missing]
    assert await refused(package(parts), "half.docx")


# ---- the separate process ----


def program(tmp_path, script: str) -> str:
    """Stands in for the Python that reads the file."""
    path = tmp_path / "python"
    path.write_text(f"#!/bin/sh\n{script}\n")
    path.chmod(0o755)
    return str(path)


async def test_a_reader_that_crashes_costs_only_the_one_file(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(sys, "executable", program(tmp_path, "kill -SEGV $$"))
        assert "damaged" in await refused(pdf("Hello"), "crash.pdf")
    assert (await extract(pdf("Hello"), "fine.pdf")).text == "Hello"


async def test_a_file_that_takes_too_long_is_given_up_and_its_reader_ended(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", program(tmp_path, f"echo $$ > {tmp_path}/pid; exec sleep 30"))
    monkeypatch.setattr(module, "SECONDS", 2)  # it has to come as far as to say its number
    assert "too long" in await refused(pdf("Hello"), "slow.pdf")
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)


async def test_a_reader_ends_when_nobody_waits_for_it_any_more(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "executable", program(tmp_path, f"echo $$ > {tmp_path}/pid; exec sleep 30"))
    reading = asyncio.create_task(extract(pdf("Hello"), "slow.pdf"))
    async with asyncio.timeout(5):
        while not (tmp_path / "pid").exists() or not (tmp_path / "pid").read_text().strip():
            await asyncio.sleep(0.01)
    reading.cancel()
    await asyncio.gather(reading, return_exceptions=True)
    with pytest.raises(ProcessLookupError):
        os.kill(int((tmp_path / "pid").read_text()), 0)


async def test_a_reader_never_sees_the_keys_in_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret")
    monkeypatch.setattr(sys, "executable", program(tmp_path, f"/usr/bin/env > {tmp_path}/seen"))
    await refused(pdf("Hello"), "a.pdf")
    assert "sk-secret" not in (tmp_path / "seen").read_text()


async def test_many_files_at_once_are_all_read():
    found = await asyncio.gather(*(extract(pdf(f"Number {number}"), f"{number}.pdf") for number in range(8)))
    assert [one.text for one in found] == [f"Number {number}" for number in range(8)]
