"""Cuts text into passages: small enough to find and to quote, and always an exact quote.

A passage ends where a sentence ends and repeats the last sentence or so of the one before, so an
answer that sits on a border is still found whole.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

SIZE = 512  # characters
OVERLAP = 50  # about this much of a passage comes again at the start of the next one

_PARAGRAPH_END = re.compile(r"\n\s*\n|\Z")
# Chinese and Japanese put no space after a full stop.
_SENTENCE = re.compile(r"\S.*?(?:[.!?](?=\s|$)|[。！？])|\S.*?$", re.DOTALL)

Span = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Piece:
    text: str
    page: int | None


def pieces(text: str, pages: list[str] | None) -> list[Piece]:
    """The passages of a file. None runs over two pages, so each can be quoted with its page."""
    if pages is None:
        return [Piece(passage, None) for passage in split(text)]
    return [Piece(passage, number) for number, page in enumerate(pages, 1) for passage in split(page)]


def split(text: str, size: int = SIZE, overlap: int = OVERLAP) -> list[str]:
    """Passages of whole sentences, up to `size` characters each."""
    passages: list[str] = []
    current: list[Span] = []
    for start, end in _sentences(text, size):
        if current and end - current[0][0] > size:
            passages.append(text[current[0][0] : current[-1][1]])
            current = [span for span in _last_sentences(current, overlap) if end - span[0] <= size]
        current.append((start, end))
    if current:
        passages.append(text[current[0][0] : current[-1][1]])
    return passages


def cut(text: str, size: int) -> list[str]:
    """Consecutive parts that together are the whole text, cut between lines or words where possible."""
    return [text[start:end] for start, end in _spans(text, 0, len(text), size)]


def _sentences(text: str, size: int) -> Iterator[Span]:
    """Where each sentence is. One that is longer than a passage comes in several spans."""
    position = 0
    for border in _PARAGRAPH_END.finditer(text):
        for match in _SENTENCE.finditer(text, position, border.start()):
            for start, end in _spans(text, match.start(), match.end(), size):
                if quote := text[start:end].strip():
                    start = text.index(quote, start)
                    yield start, start + len(quote)
        position = border.end()


def _spans(text: str, start: int, end: int, size: int) -> Iterator[Span]:
    while end - start > size:
        stop = _good_place(text, start, start + size)
        yield start, stop
        start = stop
    if start < end:
        yield start, end


def _good_place(text: str, start: int, end: int) -> int:
    """After the last line break in the second half, else after the last space there, else right at the end."""
    for mark in ("\n", " "):
        found = text.rfind(mark, start + (end - start) // 2, end)
        if found != -1:
            return found + 1
    return end


def _last_sentences(spans: list[Span], overlap: int) -> list[Span]:
    """At least one, and as many more as fit into the overlap."""
    end = spans[-1][1]
    return [span for span in spans if span is spans[-1] or end - span[0] <= overlap]
