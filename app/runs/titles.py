"""Gives a chat its name, once, after its first reply."""

import asyncio
import logging
from contextlib import aclosing

from app.models import Message
from app.providers import adapter_for
from app.providers.base import ModelInfo, ProviderError, Request, Target, Text, TextDelta, UserTurn
from app.runtime import Runtime

logger = logging.getLogger(__name__)

PROMPT = """\
Write a title for a chat that begins like this. At most six words, in the language of the chat, \
without quotes or a full stop. Answer with the title only."""
SECONDS = 30
EXCERPT = 2_000  # characters of the question and of the reply


async def title_for(
    runtime: Runtime, target: Target, model: ModelInfo, question: Message, reply: Message
) -> str | None:
    """A short title, or None when the model cannot give one. The chat then keeps its first words."""
    text = f"{question.content[:EXCERPT]}\n\n---\n\n{reply.content[:EXCERPT]}"
    request = Request(model=model, system=PROMPT, turns=[UserTurn([Text(text)])], effort=_least_effort(model))
    written = []
    try:
        async with (
            asyncio.timeout(SECONDS),
            aclosing(adapter_for(target.protocol).stream(runtime.http, target, request)) as events,
        ):
            async for event in events:
                if isinstance(event, TextDelta):
                    written.append(event.text)
    except (ProviderError, TimeoutError) as error:
        logger.info("No title from %s: %s", model.id, error)
        return None
    return clean("".join(written))


def clean(written: str) -> str | None:
    """Models add quotes, a label or a second line, whatever they were told."""
    lines = [line.strip() for line in written.strip().splitlines() if line.strip()]
    if not lines:
        return None
    title = lines[0].removeprefix("Title:").strip().strip("\"'“”„«»*#` ").rstrip(".")
    return title if 0 < len(title) <= 100 else None


def _least_effort(model: ModelInfo) -> str | None:
    if model.reasoning is None:
        return None
    if model.reasoning.can_turn_off:
        return "none"
    return model.reasoning.efforts[0] if model.reasoning.efforts else None
