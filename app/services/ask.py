"""One question to a model outside of any chat: a name for a chat, facts worth remembering."""

import asyncio
from contextlib import aclosing
from datetime import date

from app.auth import Identity
from app.errors import Problem
from app.models import Conversation
from app.providers import adapter_for
from app.providers.base import ModelInfo, Request, Target, Text, TextDelta, Usage, UserTurn
from app.runtime import Runtime
from app.services import connections, usage
from app.services.user_settings import ModelRef, UserSettings


async def ask(
    runtime: Runtime,
    me: Identity,
    target: Target,
    model: ModelInfo,
    instructions: str,
    question: str,
    seconds: float = 60,
    day: date | None = None,
) -> str:
    """The answer's text, made with as little thinking as the model allows. `day` is as in `usage.add`.

    Raises ProviderError when the model refuses, and TimeoutError after `seconds`.
    """
    request = Request(model=model, system=instructions, turns=[UserTurn([Text(question)])], effort=_least_effort(model))
    stream = adapter_for(target.protocol).stream(runtime.http, target, request)
    words, used = [], Usage()
    try:
        async with asyncio.timeout(seconds), aclosing(stream) as events:
            async for event in events:
                match event:
                    case TextDelta():
                        words.append(event.text)
                    case Usage():
                        used = event
    finally:
        if used.input or used.output:
            shown = {"input": used.input, "output": used.output, "cached": used.cached}
            shown["cost"] = usage.cost_of(model, used)
            await usage.add(runtime.db, me.user_id, target, model, shown, day=day)
    return "".join(words)


async def helper_for(
    runtime: Runtime, me: Identity, settings: UserSettings, chat: Conversation
) -> tuple[Target, ModelInfo] | None:
    """The model for small jobs: the one the person chose for them, else the chat's own."""
    wanted = [settings.helper_model, chat.settings.get("model")]
    async with runtime.db.read() as session:
        for ref in filter(None, wanted):
            try:
                return await connections.resolve(session, me, ModelRef.model_validate(ref))
            except (Problem, ValueError):
                continue  # its connection was removed or switched off, its key is gone, or nobody can read this
    return None


def _least_effort(model: ModelInfo) -> str | None:
    if model.reasoning is None:
        return None
    if model.reasoning.can_turn_off:
        return "none"
    return model.reasoning.efforts[0] if model.reasoning.efforts else None
