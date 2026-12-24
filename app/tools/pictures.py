"""Making and changing pictures, with the model that the person chose for them."""

import re
from functools import partial

from sqlalchemy import bindparam, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.errors import Problem
from app.models import Connection, Conversation, File
from app.providers.base import RATIOS, Image
from app.services import extract, files, media
from app.services.user_settings import ModelRef
from app.tools.base import Tool, ToolContext, ToolFailed, ToolResult, ToolScope
from app.tools.files import named
from app.tools.web import ruled, text_of

MOST_GIVEN = 5  # each is held in memory, and few models look at more
LONGEST_NAME = 60  # characters, without the ending
ENDINGS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}

_ENDING = re.compile(r"\.(png|jpe?g|webp|gif)\Z", re.IGNORECASE)
IS_ON = select(Connection.id).where(
    Connection.id == bindparam("connection"), Connection.user_id == bindparam("user"), Connection.enabled
)


async def offer(scope: ToolScope, session: AsyncSession) -> list[Tool]:
    chosen = scope.settings.image_model
    if await missing(session, scope.me, chosen):
        return []
    return [ruled(scope, _painter(scope.me, scope.chat, chosen))]


async def missing(session: AsyncSession, me: Identity, chosen: ModelRef | None) -> str | None:
    """What this person needs before a model can make pictures."""
    if chosen is None:
        return "No model is chosen for pictures. Choose one under Models."
    if await session.scalar(IS_ON, {"connection": chosen.connection_id, "user": me.user_id}) is None:
        return "The provider of the model for pictures is switched off. Switch it on, or choose another model."
    return None


def _painter(me: Identity, chat: Conversation, chosen: ModelRef) -> Tool:
    return Tool(
        name="create_image",
        title="Making a picture",
        description="Make a picture, or change one. Use it when the person wants a photo, a drawing, a logo or any "
        "other picture, and not for charts of real numbers or for diagrams. The person sees the finished picture at "
        "once, so do not show or describe it again.",
        schema={
            "type": "object",
            "properties": {
                "prompt": {
                    "type": "string",
                    "description": "What the picture shows: subject, surroundings, style, light, colours, and any "
                    "words in it exactly. To change a picture, say what becomes different and what stays.",
                },
                "name": {"type": "string", "description": "A short name for the file, for example red-fox."},
                "shape": {"type": "string", "enum": list(RATIOS), "description": "Leave it out when any will do."},
                "pictures": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": f"The names of up to {MOST_GIVEN} pictures from this chat, its project or the "
                    "person's library: the one to change, or others to go by.",
                },
            },
            "required": ["prompt", "name"],
        },
        run=partial(_run, me, chat, chosen),
    )


async def _run(me: Identity, chat: Conversation, chosen: ModelRef, context: ToolContext, given: dict) -> ToolResult:
    prompt, name = text_of(given, "prompt"), text_of(given, "name")
    context.progress(name)
    async with context.runtime.db.read() as session:
        there = await files.pictures(session, me.user_id, chat)
    shape = given.get("shape") if given.get("shape") in RATIOS else None
    by = [await _load(context, file) for file in _wanted(there, given.get("pictures"))]
    try:
        drawn = await media.draw(context.runtime, me, chosen, prompt, shape, by)
    except Problem as problem:
        raise ToolFailed(f"{problem.message} {problem.detail}".strip()) from problem
    taken = {file.name.casefold() for file in there}
    kept, shown = [], []
    for data in (image.data for image in drawn):
        kind, mime = extract.recognise(data, "")
        if kind == "image":  # a provider refuses the whole chat when something else is sent as one
            called = _free_name(name, ENDINGS[mime], taken)
            kept.append(await files.keep(context.runtime, me.user_id, chat.id, called, mime, data))
            shown.append(Image(data, mime))
    if not kept:
        raise ToolFailed("The model for pictures sent something that is not a picture. Another model may do better.")
    names = ", ".join(file.name for file in kept)
    return ToolResult(f"Shown to the person and kept with this chat: {names}", images=shown, files=kept)


def _wanted(there: list[File], names: object) -> list[File]:
    names = names if isinstance(names, list) else [names] if names else []
    if len(names) > MOST_GIVEN:
        raise ToolFailed(f"These are too many pictures. Name up to {MOST_GIVEN}.")
    return [named(there, str(name), "picture")[0] for name in names]


async def _load(context: ToolContext, file: File) -> Image:
    try:
        return Image(await context.runtime.storage.get(file.storage_path), file.mime)
    except FileNotFoundError as error:
        raise ToolFailed(f"{file.name}: {files.GONE}") from error


def _free_name(wanted: str, ending: str, taken: set[str]) -> str:
    """One that no other picture in reach has, because the model asks for a picture by its name."""
    name = files.tidy_name(_ENDING.sub("", wanted.strip()))[:LONGEST_NAME].strip(" .") or "picture"
    free, number = f"{name}.{ending}", 1
    while free.casefold() in taken:
        number += 1
        free = f"{name}-{number}.{ending}"
    taken.add(free.casefold())
    return free
