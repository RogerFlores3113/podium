"""Gives a chat its name, once, after its first reply."""

import logging
from datetime import date

from app.auth import Identity
from app.models import Conversation, Message
from app.providers.base import ProviderError
from app.runs.parts import storable
from app.runtime import Runtime
from app.services import ask
from app.services.chats import MARKED
from app.services.user_settings import UserSettings

logger = logging.getLogger(__name__)

PROMPT = """\
Write a title for a chat that begins like this. At most six words, in the language of the chat, \
without quotes or a full stop. Answer with the title only."""
SECONDS = 30
EXCERPT = 2_000  # characters of the question and of the reply


async def title_for(
    runtime: Runtime,
    me: Identity,
    settings: UserSettings,
    chat: Conversation,
    question: Message,
    reply: Message,
    day: date | None = None,
) -> str | None:
    """A short title, or None when no model can give one. The chat then keeps its first words."""
    helper = await ask.helper_for(runtime, me, settings, chat)
    if helper is None:
        return None
    text = f"{question.content[:EXCERPT]}\n\n---\n\n{reply.content[:EXCERPT]}"
    try:
        return clean(await ask.ask(runtime, me, *helper, PROMPT, text, SECONDS, day))
    except (ProviderError, TimeoutError) as error:
        logger.info("No title from %s: %s", helper[1].id, error)
        return None


def clean(written: str) -> str | None:
    """Models add thoughts, quotes, a label, Markdown or a second line, whatever they were told."""
    answer = storable(written).rpartition("</think>")[2]  # some local models think in the answer itself
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    if not lines:
        return None
    title = MARKED.sub(r"\2", lines[0])
    title = title.lstrip("# ").removeprefix("Title:").strip().strip("\"'“”„«»*` ").rstrip(".")
    return title if 0 < len(title) <= 100 else None
