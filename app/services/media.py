"""Pictures and dictation: for each the person chose one model, whichever model leads the chat."""

import asyncio
import logging
from collections.abc import Awaitable
from typing import Any

from app.auth import Identity
from app.errors import Problem
from app.providers import adapter_for
from app.providers.base import Drawing, Image, ModelInfo, ProviderError, Recording, Shape, Target, Usage
from app.runtime import Runtime
from app.services import connections, usage
from app.services.user_settings import ModelRef

logger = logging.getLogger(__name__)

SECONDS = 300  # a large picture takes two minutes


async def draw(
    runtime: Runtime, me: Identity, chosen: ModelRef, prompt: str, shape: Shape | None, given: list[Image]
) -> list[Image]:
    """At least one picture. `given` are the ones to change or to go by. Raises Problem."""
    target, model = await _find(runtime, me, chosen)
    drawing = Drawing(model, prompt, shape, given)
    drawn = await _in_time(target, adapter_for(target.protocol).draw(runtime.http, target, drawing))
    await _count(runtime, me, target, model, drawn.usage)
    return drawn.images


async def write_down(runtime: Runtime, me: Identity, chosen: ModelRef, recording: Recording) -> str:
    """What was said, or nothing where nobody spoke. Raises Problem."""
    target, model = await _find(runtime, me, chosen)
    written = await _in_time(target, adapter_for(target.protocol).transcribe(runtime.http, target, model.id, recording))
    await _count(runtime, me, target, model, written.usage)
    return written.text


async def _find(runtime: Runtime, me: Identity, chosen: ModelRef) -> tuple[Target, ModelInfo]:
    if me.guest:
        raise Problem(403, "guests_cannot", "Guests can only chat. Sign in to use your own models.")
    async with runtime.db.read() as session:
        return await connections.resolve(session, me, chosen)


async def _in_time(target: Target, answer: Awaitable[Any]) -> Any:
    try:
        async with asyncio.timeout(SECONDS):
            return await answer
    except ProviderError as error:
        raise connections.as_problem(error) from error
    except TimeoutError as error:
        raise Problem(422, "network", f"{target.name} took too long. Try again, or choose another model.") from error


async def _count(runtime: Runtime, me: Identity, target: Target, model: ModelInfo, used: Usage) -> None:
    """Many models for this are paid by the picture or by the minute, and then nobody tells tokens."""
    if not (used.input or used.output or used.cost):
        return
    shown = {"input": used.input, "output": used.output, "cached": used.cached}
    try:
        await usage.add(runtime.db, me.user_id, target, model, shown | {"cost": usage.cost_of(model, used)})
    except Exception:  # what was paid for is here, and must not be lost over the sum of the month
        logger.exception("The tokens of %s could not be counted", model.id)
