"""Rough token counts, made without the model's own tokenizer.

They decide what fits, not what is shown: the provider's own count is saved with every reply.
Slightly too high is the safe side.
"""

import json

from app.providers.base import Block, Image, Pdf, ReplyTurn, Text, ToolSpec, UserTurn

BYTES_PER_TOKEN = 3.5
IMAGE_TOKENS = 1_600
PDF_PAGE_BYTES = 3_000  # of text on a page, to guess how many pages the model will see as pictures


def of_text(text: str) -> int:
    return int(len(text.encode()) / BYTES_PER_TOKEN) + 1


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
        total += sum(of_text(json.dumps(call.input)) + 10 for call in step.calls)
        total += sum(of_block(block) for outcome in step.outcomes for block in outcome.blocks)
        total += of_text(json.dumps(step.replay)) // 2 if step.replay else 0
    return total


def of_tools(tools: list[ToolSpec]) -> int:
    return sum(of_text(json.dumps([tool.name, tool.description, tool.schema])) for tool in tools)
