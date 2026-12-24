"""Starts runs, keeps track of them, and lets browsers watch, stop and approve."""

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.db import now
from app.errors import Problem, invalid, not_found
from app.models import Conversation, File, Message, Project, Skill
from app.providers.base import Block, ModelInfo, Target
from app.providers.profiles import responses_profile
from app.runs import context
from app.runs.feed import Feed
from app.runs.parts import UserPart, file_ids, message_out, plain_text, settled, storable
from app.runs.reply import Brief, Reply
from app.runs.titles import title_for
from app.runtime import Runtime
from app.services import chats, connections, files, guests, memories, projects, usage, user_settings
from app.services.user_settings import ModelRef, UserSettings
from app.tools import tools_for
from app.tools.base import Tool, ToolScope

logger = logging.getLogger(__name__)

SAVE_SECONDS = 2  # how much of a reply a crash can lose
SAVE_AGAIN = (1, 2, 4, 8, 15, 30)  # seconds between the attempts to save a finished reply
PATIENCE = 5  # seconds a new message waits for the save of the reply before it
KEPT = 8  # chats whose messages stay in memory. Loading a long one takes longer than all else before a reply
NOT_SAVED = "Podium could not save this reply. Copy it before you leave this page, and check that the disk has room."
Decision = Literal["allow", "chat", "always", "deny"]


class NewChat(BaseModel):
    """What a chat starts with. Ignored when the chat exists."""

    project_id: uuid.UUID | None = None
    temporary: bool = False


class NewMessage(BaseModel):
    id: uuid.UUID
    parts: list[UserPart] = Field(min_length=1)


class NewReply(BaseModel):
    id: uuid.UUID
    model: ModelRef
    effort: str | None = None


class RunOptions(BaseModel):
    """How the composer was set. Kept with the chat, so it opens the same way again."""

    web: bool = False
    memory: bool = True
    off: list[str] = []  # tools and "mcp:<server id>" switched off for this chat
    params: dict[str, float | int | str | bool] = {}  # set by hand, for example temperature
    context_limit: int | None = Field(None, ge=1_000)


class NewRun(BaseModel):
    """A send, an edit, another try, or one question to several models.

    The browser makes the ids. It can show everything before the server answers, and sending the
    same request twice does no harm.
    """

    chat_id: uuid.UUID
    chat: NewChat = NewChat()
    parent_id: uuid.UUID | None = None  # what the message follows, or what to answer again
    message: NewMessage | None = None
    replies: list[NewReply] = Field(min_length=1, max_length=4)
    options: RunOptions = RunOptions()
    time_zone: str = "UTC"


@dataclass(frozen=True, slots=True)
class _Order:
    """A reply that was asked for, with its model looked up."""

    id: uuid.UUID
    target: Target
    model: ModelInfo
    effort: str | None


@dataclass(frozen=True, slots=True)
class _Question:
    """A tool call that waits for the person."""

    tool: Tool
    answer: asyncio.Future


class Run:
    """The replies to one message, from the first request to the last saved word."""

    def __init__(
        self,
        runtime: Runtime,
        me: Identity,
        chat: Conversation,
        path: list[Message],
        orders: list[_Order],
        replies: list[Message],
        options: RunOptions,
        settings: UserSettings,
        day: date,
    ):
        self.id = uuid.uuid4()
        self.runtime = runtime
        self.me = me
        self.chat = chat
        self.path = path
        self.orders = orders
        self.options = options
        self.settings = settings
        self.day = day  # where the person is
        self.feed = Feed(self._snapshot)
        self.saved = asyncio.Event()  # set when nothing more is written into the replies
        self.replies = [
            Reply(runtime, message, self.feed, partial(self._brief, order), partial(self._ask, message.id))
            for message, order in zip(replies, orders, strict=True)
        ]
        self._allowed: set[str] = set(chat.settings.get("allowed_tools", []))  # as _yes_for writes them
        self._always: set[str] = set()  # the same for rules that were changed since the replies began
        self._questions: dict[tuple[uuid.UUID, int], _Question] = {}  # by message and part
        self._tasks: list[asyncio.Task] = []
        self._naming: asyncio.Task | None = None
        self._stopped: str | None = None

    @property
    def answering(self) -> bool:
        return not self.saved.is_set()

    @property
    def written(self) -> bool:
        """Every reply has ended. The last words may still have to be saved."""
        return all(reply.message.status != "running" for reply in self.replies)

    @property
    def waiting(self) -> bool:
        """Nothing goes on until the person answers a question."""
        return bool(self._questions)

    # ---- for the person ----

    def stop(self, status: str = "stopped") -> None:
        self._stopped = status
        for task in self._tasks:
            task.cancel(status)
        self.stop_naming()

    def stop_naming(self) -> None:
        """A new message matters more, above all to a model that answers one request at a time."""
        if self._naming:
            self._naming.cancel()

    def rename(self, title: str) -> None:
        """Who watches sees the new name at once, and who comes later does not get the old one."""
        self.chat.title = title
        self.feed.send({"type": "title", "chat_id": str(self.chat.id), "title": title})

    async def answer(self, message_id: uuid.UUID, index: int, decision: Decision) -> None:
        question = self._questions.get((message_id, index))
        if question is None or question.answer.done():
            raise not_found("question")
        if decision == "always" and question.tool.allow_always:
            await question.tool.allow_always()
            self._always.add(_yes_for(question.tool))
        elif decision == "chat":
            self._allowed.add(_yes_for(question.tool))
            await self._remember_allowed()
        for waiting in self._questions.values():
            if (waiting is question or self._is_allowed(waiting.tool)) and not waiting.answer.done():
                waiting.answer.set_result(decision != "deny")

    def _is_allowed(self, tool: Tool) -> bool:
        return _yes_for(tool) in self._allowed | self._always

    async def _remember_allowed(self) -> None:
        async with self.runtime.db.write() as session:
            chat = await session.get(Conversation, self.chat.id)
            if chat:
                chat.settings = chat.settings | {"allowed_tools": sorted(self._allowed)}

    async def _ask(self, message_id: uuid.UUID, index: int, tool: Tool) -> bool:
        if self._is_allowed(tool):
            return True
        question = _Question(tool, asyncio.get_running_loop().create_future())
        self._questions[message_id, index] = question
        try:
            return await question.answer
        finally:
            del self._questions[message_id, index]

    # ---- the work ----

    async def work(self) -> None:
        """Until every reply is written and saved."""
        saver = asyncio.create_task(self._save_now_and_then())
        self._tasks = [asyncio.create_task(reply.make()) for reply in self.replies]
        if self._stopped:  # before there was anything to stop
            self.stop(self._stopped)
        await asyncio.wait(self._tasks)
        saver.cancel()
        await asyncio.wait([saver])  # only then is it known what it could not save
        for reply in self.replies:
            reply.end(self._stopped or "stopped")  # one that was stopped before it began
        await self._save_to_the_end()
        await self._add_up()

    async def finish(self) -> None:
        """What the next message does not have to wait for."""
        if not self._stopped:
            self._naming = asyncio.create_task(self._name_chat())
            await asyncio.wait([self._naming])
        self.feed.close()

    async def _brief(self, order: _Order) -> Brief:
        options, settings, chat = self.options, self.settings, self.chat
        provider_search = self._provider_searches(order)
        scope = ToolScope(
            runtime=self.runtime,
            me=self.me,
            chat=chat,
            web=options.web and not provider_search,
            memory=settings.memory and options.memory and not chat.temporary,
            off=frozenset(options.off) | {name for name, rule in settings.tool_rules.items() if rule == "off"},
            settings=settings,
        )
        tools = await tools_for(scope)
        can = {tool.name for tool in tools}
        before = [part for message in self.path for part in message.parts]
        async with self.runtime.db.read() as session:
            project = await session.get(Project, chat.project_id) if chat.project_id else None
            attached = await files.get_files(session, self.me.user_id, file_ids(before))
            asked_for_one = any(part["type"] == "skill" for part in before)
            known = await self._skills(session) if asked_for_one or "use_skill" in can else {}
            names = select(File.name).where(File.project_id == chat.project_id).order_by(File.created_at)
            project_files = list(await session.scalars(names)) if project else []

        async def read(file: File, among: int) -> list[Block]:
            return await files.blocks_for(self.runtime, file, order.model, among)

        return Brief(
            target=order.target,
            model=order.model,
            effort=order.effort,
            system=context.system_prompt(
                settings,
                project,
                project_files if "read_file" in can else [],
                list(known.values()) if "use_skill" in can else [],
            ),
            turns=await context.turns_of(
                self.path, attached, known, read, context.author_of(order.target, order.model)
            ),
            before=before,
            tools=tools,
            provider_search=provider_search,
            params=options.params,
            context_limit=options.context_limit,
        )

    async def _skills(self, session: AsyncSession) -> dict[str, context.SkillText]:
        wanted = select(Skill).where(Skill.user_id == self.me.user_id, Skill.enabled).order_by(Skill.name)
        skills = await session.scalars(wanted)
        return {skill.name: context.SkillText(skill.name, skill.description, skill.body) for skill in skills}

    def _provider_searches(self, order: _Order) -> bool:
        """Its own search is the better one, but not at the price of all other tools."""
        if not (self.options.web and order.model.web_search):
            return False
        wanted = self.settings.search_engine
        return wanted == "provider" or (wanted == "auto" and responses_profile(order.target.preset).search_beside_tools)

    async def _name_chat(self) -> None:
        """The chat already shows its first words. A model finds something better, if that is wanted."""
        chat, reply = self.chat, self.replies[0]
        wanted = self.settings.name_chats == "model" and not chat.named_by_user and not chat.temporary
        if not wanted or chat.settings.get("titled") or reply.message.status != "complete":
            return
        question = next(message for message in self.path if message.role == "user")
        title = await title_for(self.runtime, self.me, self.settings, chat, question, reply.message, self.day)
        async with self.runtime.db.write() as session:
            current = await session.get(Conversation, chat.id)
            if current is None or current.named_by_user:
                return
            current.settings = current.settings | {"titled": True}
            current.title = title or current.title
        if title:
            self.rename(title)

    def _snapshot(self) -> dict:
        messages = [message_out(message) for message in (*self.path[-1:], *(reply.message for reply in self.replies))]
        about = {"run_id": str(self.id), "chat_id": str(self.chat.id), "title": self.chat.title}
        return {"type": "snapshot", **about, "messages": messages}

    # ---- saving ----

    async def _save_now_and_then(self) -> None:
        while True:
            await asyncio.sleep(SAVE_SECONDS)
            try:
                await self._save()
            except Exception:
                logger.exception("A reply could not be saved yet")

    async def _save_to_the_end(self) -> None:
        """Nothing else has the finished replies, and a full disk or a busy database can be better in a moment."""
        for pause in SAVE_AGAIN:
            try:
                return await self._save()
            except Exception:
                logger.exception("A finished reply could not be saved yet")
                await asyncio.sleep(pause)
        try:
            await self._save()
        except Exception:
            for message in (reply.message for reply in self.replies):
                message.status, message.error = "error", {"kind": "not_saved", "message": NOT_SAVED, "detail": ""}
                self.feed.send({"type": "message", "message": message_out(message)})
            raise

    async def _add_up(self) -> None:
        for order, reply in zip(self.orders, self.replies, strict=True):
            if used := reply.message.usage:
                await usage.add(self.runtime.db, self.me.user_id, order.target, order.model, used, 1, self.day)

    async def _save(self) -> None:
        changed = [reply for reply in self.replies if reply.dirty]
        if not changed:
            return
        for reply in changed:
            reply.dirty = False
        try:
            async with self.runtime.db.write() as session:
                for message in (reply.message for reply in changed):
                    message.content = plain_text(message.parts)
                    values = {name: getattr(message, name) for name in _MADE}
                    await session.execute(update(Message).where(Message.id == message.id).values(values))
                touched = update(Conversation).where(Conversation.id == self.chat.id).values(updated_at=now())
                await session.execute(touched)
        except BaseException:  # cut off as well, when the run ends in the middle of a save
            for reply in changed:
                reply.dirty = True
            raise


_MADE = ("parts", "content", "status", "usage", "error", "replay", "finished_at")


class RunManager:
    def __init__(self, runtime: Runtime):
        self._runtime = runtime
        self._runs: dict[uuid.UUID, Run] = {}
        self._tasks: set[asyncio.Task] = set()
        # Runs that are being set up, by person and chat, with the id of their first reply.
        self._starting: dict[tuple[Identity, uuid.UUID], tuple[uuid.UUID, asyncio.Task[Run]]] = {}
        self._kept: dict[uuid.UUID, list[Message]] = {}  # by chat, down to its last reply. The newest comes last
        self._closing = False

    async def start(self, me: Identity, wanted: NewRun) -> Run:
        """Saves the message, begins the replies and returns at once."""
        if self._closing:
            raise Problem(503, "closing", "Podium is closing. Start it again to go on.")
        first = wanted.replies[0].id
        for run in self.of_chat(me, wanted.chat_id):
            if run.replies[0].message.id == first:
                return run  # the same request again, after a lost connection
            if run.answering:
                await _until_saved(run)
                return await self.start(me, wanted)
            run.stop_naming()
        place = me, wanted.chat_id
        if place not in self._starting:
            self._starting[place] = first, asyncio.create_task(self._begin(me, wanted))
        begun, beginning = self._starting[place]
        if begun != first:
            raise _busy()
        return await asyncio.shield(beginning)

    def get(self, me: Identity, run_id: uuid.UUID) -> Run:
        run = self._runs.get(run_id)
        if run is None or run.me != me:
            raise not_found("run")
        return run

    def of_chat(self, me: Identity, chat_id: uuid.UUID) -> list[Run]:
        return [run for run in self._runs.values() if run.me == me and run.chat.id == chat_id]

    def active(self, me: Identity) -> list[Run]:
        return [run for run in self._runs.values() if run.me == me and run.answering]

    async def wait(self, run: Run) -> None:
        """Until everything about this run is saved."""
        while run.id in self._runs:
            await asyncio.wait(self._tasks, return_when=asyncio.FIRST_COMPLETED)

    async def close(self) -> None:
        """Podium is ending. What was written so far is saved and marked as cut off."""
        self._closing = True
        for run in self._runs.values():
            run.stop("interrupted")
        if self._tasks:
            _, late = await asyncio.wait(self._tasks, timeout=5)
            for task in late:
                task.cancel()

    async def sweep(self) -> None:
        """Replies that a crash left unfinished. Nobody is working on them any more."""
        async with self._runtime.db.write() as session:
            for message in await session.scalars(select(Message).where(Message.status == "running")):
                message.status, message.finished_at = "interrupted", now()
                message.parts = settled(message.parts)

    async def _begin(self, me: Identity, wanted: NewRun) -> Run:
        try:
            run = await self._set_up(me, wanted)
            self._runs[run.id] = run
        finally:
            del self._starting[me, wanted.chat_id]
        task = asyncio.create_task(self._carry(run))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return run

    async def _carry(self, run: Run) -> None:
        try:
            await run.work()
            self._keep(run)
            run.saved.set()
            await run.finish()
        except Exception:
            logger.exception("A run failed")
            run.feed.close()
        finally:
            run.saved.set()
            del self._runs[run.id]

    def _keep(self, run: Run) -> None:
        self._kept.pop(run.chat.id, None)
        self._kept[run.chat.id] = [*run.path, run.replies[0].message]
        if len(self._kept) > KEPT:
            del self._kept[next(iter(self._kept))]

    async def _path_to(self, last: uuid.UUID | None, chat: Conversation, session: AsyncSession) -> list[Message]:
        """Only runs change messages, so what the last one left in memory still holds. A chat that was deleted, and
        begun again with the same id, has another last message or none."""
        kept = self._kept.get(chat.id)
        if kept and last == kept[-1].id == chat.leaf_id:
            return list(kept)
        return await chats.branch(session, chat.id, last)

    async def _set_up(self, me: Identity, wanted: NewRun) -> Run:
        db = self._runtime.db
        async with db.read() as session:
            settings = await user_settings.load(session, me.user_id)
            orders = [
                _Order(reply.id, *await connections.resolve(session, me, reply.model), reply.effort)
                for reply in wanted.replies
            ]
        async with db.write() as session:
            await guests.count_replies(session, me, len(orders))
            chat = await self._open_chat(session, me, wanted)
            path = await self._path_to(wanted.parent_id, chat, session)
            if wanted.parent_id and not path:
                raise not_found("message")
            added = []
            if wanted.message:
                added = [await self._new_message(session, me, chat, path, wanted, settings)]
            elif not path or path[-1].role != "user":
                raise invalid("Only a message of yours can be answered again.")
            path += added
            at = now()  # one time for all, which is how a browser finds those that belong side by side
            replies = [_placeholder(me, chat, path[-1], order, at) for order in orders]
            await self._add_new(session, added + replies)
            chat.leaf_id = replies[0].id
            chat.updated_at = now()
            chat.title = chat.title or chats.title_from(path[0].content or _file_names(path[0].parts))
            chat.settings = chat.settings | {
                "model": wanted.replies[0].model.model_dump(mode="json"),
                "effort": wanted.replies[0].effort,
                "options": wanted.options.model_dump(mode="json"),
            }
        day = _local_time(wanted.time_zone).date()
        return Run(self._runtime, me, chat, path, orders, replies, wanted.options, settings, day)

    async def _open_chat(self, session, me: Identity, wanted: NewRun) -> Conversation:
        chat = await session.get(Conversation, wanted.chat_id)
        if chat:
            chats.check_owner(chat, me.user_id)
            if chat.leaf_id:
                return chat
        if wanted.chat.project_id:
            await projects.get_project(session, me.user_id, wanted.chat.project_id)
        if chat is None:
            chat = Conversation(id=wanted.chat_id, user_id=me.user_id, settings={})
            session.add(chat)
        # Also for one that a file has made before the first message: it knew nothing of these.
        chat.project_id = wanted.chat.project_id
        chat.temporary = wanted.chat.temporary
        await session.flush()
        return chat

    async def _new_message(
        self, session, me: Identity, chat: Conversation, path: list[Message], wanted: NewRun, settings: UserSettings
    ) -> Message:
        parts = [storable(part.model_dump(mode="json")) for part in wanted.message.parts]
        attached = await files.get_files(session, me.user_id, file_ids(parts))
        for index, part in enumerate(parts):
            if part["type"] == "file":
                file = attached.get(uuid.UUID(part["file_id"]))
                if file is None:
                    raise not_found("file")
                parts[index] = files.as_part(file)
        await files.bring_along(session, chat, attached.values())
        told = settings.memory and wanted.options.memory and not chat.temporary
        remembered = await memories.always_told(session, me.user_id) if told else []
        return Message(
            id=wanted.message.id,
            conversation_id=chat.id,
            parent_id=path[-1].id if path else None,
            user_id=me.user_id,
            role="user",
            status="complete",
            parts=parts,
            content=plain_text(parts),
            context=context.current_context(_local_time(wanted.time_zone), remembered, path),
            created_at=now(),
        )

    async def _add_new(self, session, messages: list[Message]) -> None:
        session.add_all(messages)
        try:
            await session.flush()
        except IntegrityError as error:  # the browser makes the ids, and these are taken
            message = "This message was sent already. Reload the chat to see the reply."
            raise Problem(409, "already_sent", message) from error


def _yes_for(tool: Tool) -> str:
    """What a yes for the whole chat covers: this tool, and only as long as it stays the same."""
    return f"{tool.name}@{tool.version}" if tool.version else tool.name


async def _until_saved(run: Run) -> None:
    """A browser sends the next message as soon as it has the last word, a moment before that is saved."""
    if not run.written:
        raise _busy()
    try:
        async with asyncio.timeout(PATIENCE):
            await run.saved.wait()
    except TimeoutError:
        raise _busy() from None


def _busy() -> Problem:
    return Problem(409, "busy", "This chat is still answering. Stop it first, or wait until it is done.")


def _placeholder(me: Identity, chat: Conversation, question: Message, order: _Order, at: datetime) -> Message:
    target, model = order.target, order.model
    return Message(
        id=order.id,
        conversation_id=chat.id,
        parent_id=question.id,
        user_id=me.user_id,
        role="assistant",
        status="running",
        parts=[],
        content="",
        model={
            "connection_id": target.id,
            "connection": target.name,
            "id": model.id,
            "name": model.name or model.id,
            "effort": order.effort,
        },
        created_at=at,
    )


def _file_names(parts: list[dict]) -> str:
    return ", ".join(part["name"] for part in parts if part["type"] == "file")


def _local_time(time_zone: str) -> datetime:
    try:
        return now().astimezone(ZoneInfo(time_zone))
    except (ZoneInfoNotFoundError, ValueError):
        return now()
