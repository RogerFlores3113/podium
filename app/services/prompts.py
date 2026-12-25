"""Text to reuse, put into the composer with /name."""

import re
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import now
from app.errors import Problem, invalid, not_found
from app.models import Prompt
from app.runs.parts import storable

LONGEST_NAME = 64
_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


async def listed(session: AsyncSession, user_id: str) -> list[Prompt]:
    return list(await session.scalars(select(Prompt).where(Prompt.user_id == user_id).order_by(Prompt.name)))


async def get_prompt(session: AsyncSession, user_id: str, prompt_id: uuid.UUID) -> Prompt:
    prompt = await session.get(Prompt, prompt_id)
    if prompt is None or prompt.user_id != user_id:
        raise not_found("prompt")
    return prompt


async def add(session: AsyncSession, user_id: str, name: str, content: str) -> Prompt:
    prompt = Prompt(user_id=user_id, name=checked_name(name, "prompt"), content=_checked(content))
    session.add(prompt)
    await flush(session, "prompt", prompt.name)
    return prompt


async def change(session: AsyncSession, user_id: str, prompt_id: uuid.UUID, changes: dict) -> Prompt:
    """What is in `changes`: `name`, `content`."""
    prompt = await get_prompt(session, user_id, prompt_id)
    if "name" in changes:
        prompt.name = checked_name(changes["name"], "prompt")
    if "content" in changes:
        prompt.content = _checked(changes["content"])
    prompt.updated_at = now()
    await flush(session, "prompt", prompt.name)
    return prompt


def _checked(content: str) -> str:
    """Kept as it was typed: spaces and placeholders like {{topic}} are part of it."""
    content = storable(content)
    if not content.strip():
        raise invalid("A prompt needs some text.")
    return content


# ---- for prompts and skills: both are typed after a slash ----


def checked_name(name: str, what: str) -> str:
    if len(name) > LONGEST_NAME or not _NAME.fullmatch(name):
        raise invalid(
            f"The name of a {what} has only small letters, digits and single hyphens, like weekly-report, "
            f"and at most {LONGEST_NAME} characters."
        )
    return name


async def flush(session: AsyncSession, what: str, name: str) -> None:
    """The database says whether a name is free. Asking it before would leave a gap for a second request."""
    try:
        await session.flush()
    except IntegrityError as error:
        raise Problem(409, "name_taken", f"You already have a {what} named {name}. Choose another name.") from error
