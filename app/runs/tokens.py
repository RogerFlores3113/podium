"""Token counts made without the model's own tokenizer.

They decide what fits, not what is shown: the provider's own count is saved with every reply.
"""

import json
import re
from typing import Any

from app.providers.base import Block, Image, Pdf, ReplyTurn, Text, ToolSpec, UserTurn

IMAGE_TOKENS = 1_600
PDF_PAGE_BYTES = 3_000  # of text on a page, to guess how many pages the model will see as pictures
AT_ONCE = 50_000  # characters. Python does nothing else while it counts them, and a book would take a while
_KINDS = re.compile(r"([A-Za-z]+)|(\d+)|([\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af])|([^\x00-\x7f])|(\n\s*)|([^\w\s]|_)")
_ESCAPED = re.compile(r"\\+u[0-9a-f]{4}")  # how JSON can write a letter outside of ASCII
_counted: dict[int, int] = {}  # by the text's hash: a long chat is counted again with every message


def of_text(text: str) -> int:
    """Within a few percent of a real tokenizer for prose in most languages, and for code and tables."""
    fingerprint = hash(text)
    if fingerprint not in _counted:
        if len(_counted) > 50_000:
            _counted.clear()
        _counted[fingerprint] = _estimate(text)
    return _counted[fingerprint]


def _estimate(text: str) -> int:
    return round(1 + sum(_weight(text[start : start + AT_ONCE]) for start in range(0, len(text), AT_ONCE)))


def _weight(text: str) -> float:
    """The numbers were fitted to OpenAI's o200k_base. Other tokenizers differ from it by about a tenth."""
    total = 0.0
    for word, digits, east_asian, other, line, mark in _KINDS.findall(text):
        if word:
            total += 0.82 + 0.35 * max(0, len(word) - 6)
        elif digits:
            total += 1.38 * ((len(digits) + 2) // 3)
        elif east_asian:
            total += 0.73
        elif other:
            total += 0.31
        elif line:
            total += 1.46
        elif mark:
            total += 0.58
    return total


def of_block(block: Block) -> int:
    match block:
        case Text(text):
            return of_text(text)
        case Image():
            return IMAGE_TOKENS
        case Pdf(text=text):
            return of_text(text) + IMAGE_TOKENS * (len(text.encode()) // PDF_PAGE_BYTES + 1)


def of_turn(turn: UserTurn | ReplyTurn) -> int:
    if isinstance(turn, UserTurn):
        return sum(of_block(block) for block in turn.blocks)
    total = 0
    for step in turn.steps:
        total += of_text(step.text)
        total += sum(of_text(json.dumps(call.input, ensure_ascii=False)) + 10 for call in step.calls)
        total += sum(of_block(block) for outcome in step.outcomes for block in outcome.blocks)
        total += _of_kept(step.replay) // 2  # it repeats the text and the calls
    return total


def _of_kept(value: Any) -> int:
    """The words in what goes back to the same model, wherever they stand in it."""
    match value:
        case str():
            return of_text(_ESCAPED.sub("é", value) if "\\u" in value else value)
        case dict():
            return sum(map(_of_kept, value.values()))
        case list():
            return sum(map(_of_kept, value))
    return 0


def of_tools(tools: list[ToolSpec]) -> int:
    return sum(of_text(json.dumps([tool.name, tool.description, tool.schema], ensure_ascii=False)) for tool in tools)
