"""The built-in tools, their rules, and the keys some of them need."""

from dataclasses import dataclass
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import App, Me
from app.auth import Identity
from app.models import File
from app.runtime import Runtime
from app.services import keys, skills, user_settings, web
from app.services.user_settings import UserSettings
from app.tools import pictures, python
from app.tools.base import Rule

router = APIRouter(tags=["tools"])


@dataclass(frozen=True, slots=True)
class BuiltIn:
    """A tool as the settings describe it. What the model reads about it stands with the tool itself."""

    name: str
    title: str
    description: str
    usual: Rule = "allow"


# In the order in which a person reads them. A test compares the list with what chats are really offered.
BUILT_IN = (
    BuiltIn("web_search", "Search the web", "Finds pages with the search engine you chose."),
    BuiltIn("read_page", "Read pages", "Opens a web page or a document at an address and reads its text."),
    BuiltIn("search_files", "Search files", "Finds passages in the files of a chat, its project and your library."),
    BuiltIn("read_file", "Read files", "Reads one of these files from its beginning."),
    BuiltIn("search_chats", "Search earlier chats", "Finds earlier chats when you refer to one."),
    BuiltIn("read_chat", "Read earlier chats", "Reads what was said in an earlier chat."),
    BuiltIn("search_memories", "Search memories", "Looks up what Podium remembers about you."),
    BuiltIn("save_memory", "Save memories", "Remembers something about you for later chats."),
    BuiltIn("use_skill", "Use skills", "Loads the instructions of a skill when a task fits it."),
    BuiltIn("create_image", "Make pictures", "Makes and changes pictures with the model you chose for them."),
    BuiltIn(
        "run_python",
        "Run Python",
        "Calculates, works with your files, draws charts and makes new files, on a separate computer at E2B.",
    ),
)


class ToolOut(BaseModel):
    name: str
    title: str
    description: str
    rule: Literal["allow", "ask", "off"]  # changed through PATCH /settings, in tool_rules
    usual: Rule  # the rule of somebody who never changed it
    missing: str | None  # what is needed before any chat can use it


class EngineOut(BaseModel):
    id: str  # what settings.search_engine takes, and the name of its key in /secrets
    name: str
    description: str
    needs: Literal["key", "address", "nothing"]
    ready: bool
    key_url: str | None  # the page where a person gets a key


class SecretOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    hint: str  # its last characters. Empty where the server lends its own
    source: Literal["saved", "environment"] = Field(serialization_alias="from")


class SecretIn(BaseModel):
    value: str  # a key, or the address of a server


@router.get("/tools")
async def list_tools(app: App, me: Me) -> list[ToolOut]:
    async with app.db.read() as session:
        chosen = await user_settings.load(session, me.user_id)
    missing = await _missing(app, me, chosen)
    return [
        ToolOut(
            name=tool.name,
            title=tool.title,
            description=tool.description,
            rule=chosen.tool_rules.get(tool.name, tool.usual),
            usual=tool.usual,
            missing=missing.get(tool.name),
        )
        for tool in BUILT_IN
    ]


@router.get("/search-engines")
async def list_search_engines(app: App, me: Me) -> list[EngineOut]:
    async with app.db.read() as session:
        ready = {engine.name for engine in await web.ready_engines(session, me)}
    return [
        EngineOut(
            id=engine.name,
            name=engine.title,
            description=engine.description,
            needs=engine.needs or "nothing",
            ready=engine.name in ready,
            key_url=keys.SERVICES[engine.name].page if engine.needs else None,
        )
        for engine in web.ENGINES.values()
    ]


@router.get("/secrets")
async def list_secrets(app: App, me: Me) -> list[SecretOut]:
    """The keys this person can use, with those from the environment."""
    async with app.db.read() as session:
        available = await keys.available(session, me)
    return [available[name] for name in keys.SERVICES if name in available]


@router.put("/secrets/{name}")
async def save_secret(name: str, body: SecretIn, app: App, me: Me) -> SecretOut:
    return await keys.store(app, me, name, body.value)


@router.delete("/secrets/{name}", status_code=204)
async def delete_secret(name: str, app: App, me: Me) -> None:
    await keys.forget(app, me, name)


async def _missing(app: Runtime, me: Identity, chosen: UserSettings) -> dict[str, str | None]:
    """What each tool waits for, by its name. The tools themselves decide the same way whether to be offered."""
    may_have_text = File.text.is_not(None) | (File.status == "processing")
    async with app.db.read() as session:
        has_files = await session.scalar(select(exists().where(File.user_id == me.user_id, may_have_text)))
        has_skills = bool(await skills.enabled_names(session, me.user_id))
        for_search = await _missing_for_search(session, me, chosen.search_engine)
        for_pictures = await pictures.missing(session, me, chosen.image_model)
        for_python = await python.missing(session, me)
    files = None if has_files else "There is no file with a text yet. Add one to a chat, a project or your library."
    memory = None if chosen.memory else "Memory is switched off. Switch it on first."
    chats = memory or (None if chosen.past_chats else "Earlier chats are switched off. Switch them on first.")
    return {
        "web_search": for_search,
        "search_files": files,
        "read_file": files,
        "search_chats": chats,
        "read_chat": chats,
        "search_memories": memory,
        "save_memory": memory,
        "use_skill": None if has_skills else "There is no skill to use yet. Add one, or switch one on.",
        "create_image": for_pictures,
        "run_python": for_python,
    }


async def _missing_for_search(session: AsyncSession, me: Identity, wanted: str) -> str | None:
    if await web.engine_for(session, me, wanted):
        return None
    if wanted == "provider":
        return "You leave searching to the model's provider. Choose a search engine to use this tool."
    engine = web.ENGINES.get(wanted)
    if engine is None:
        return "The search engine you chose does not exist any more. Choose another one."
    need = "the address of your server" if engine.needs == "address" else "a key"
    return f"{engine.title} needs {need} before it can search. Add one, or choose another engine."
