"""Turns a chat into the request a model gets.

The system prompt and the tool list stay the same from message to message, so providers can reuse
what they already read. Whatever changes (the date, new memories) travels with the message it
came up in, and is saved with it.
"""

import re
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from datetime import datetime

from app.models import File, Message, Project
from app.providers.base import (
    Block,
    Image,
    ModelInfo,
    Pdf,
    ReplyTurn,
    Step,
    Target,
    Text,
    ToolCall,
    ToolOutcome,
    ToolSpec,
    UserTurn,
)
from app.runs import tokens
from app.runs.parts import file_ids
from app.services.user_settings import UserSettings
from app.tools.base import Heard

BASE_PROMPT = """\
You are a helpful assistant in Podium, the person's own chat app. Answer in the language they write in.
Podium shows Markdown, tables, code blocks with a language name, Mermaid diagrams, and LaTeX math in $ or $$."""

DECLINED = "The user declined this tool call."
UNFINISHED = "This call did not finish."
LEFT_OUT = "[This result was left out to make room. Call the tool again if it is still needed.]"
CUT = "\n[Cut here to make room. Ask for less at once if the rest is needed.]"
OLD_PICTURE = "[{}: an older picture, left out to make room]"

# When older messages have to go, this share of the space goes at once. Dropping a little with
# every message would change the beginning every time, and no provider could reuse it.
BREATHING_ROOM = 0.3
# Pictures of earlier messages in one request, in bytes. Anthropic takes 32 MB, and text makes them a third larger.
PICTURES_SENT = 20_000_000
SMALL_PICTURE = 1_000_000  # a smaller one counts for this much, so there are never more than 20 of them
REPLY_SHARE = 0.25  # of a model's context, kept free for its answer
REPLY_TOKENS = 16_000
SMALLEST_RESULT = 200  # tokens of a tool's result that stay, however little room there is
# These tools bring in nothing that a stranger wrote.
_OF_THEIR_OWN = {"save_memory", "search_memories", "use_skill", "create_image"}
# These can give back what the model itself wrote, for example an address that it put together.
_ECHOES = {"save_memory", "search_memories", "create_image", "run_python", "search_chats", "read_chat"}
_CONTEXT = re.compile(r"<context>\n(?:(?!<context>\n).)*\n</context>\Z", re.DOTALL)


@dataclass(frozen=True, slots=True)
class SkillText:
    name: str
    description: str
    body: str


def system_prompt(
    settings: UserSettings, project: Project | None, project_files: list[str], skills: list[SkillText]
) -> str:
    sections = [BASE_PROMPT]
    if settings.about:
        sections.append(f"# About the person\n{settings.about}")
    if settings.instructions:
        sections.append(f"# How they want you to answer\n{settings.instructions}")
    if project and project.instructions:
        sections.append(f"# This chat belongs to the project {project.name!r}\n{project.instructions}")
    if project_files:
        names = "\n".join(f"- {name}" for name in project_files)
        sections.append(f"# Files of this project\nSearch or read them with the file tools.\n{names}")
    if skills:
        lines = "\n".join(f"- {skill.name}: {skill.description}" for skill in skills)
        sections.append(f"# Skills\nWhen one fits the task, read it with the use_skill tool first.\n{lines}")
    return "\n\n".join(sections)


def current_context(now: datetime, memories: list[str], path: list[Message]) -> str | None:
    """What the model should know at this moment. None when it was told the same before."""
    lines = [f"Today is {now:%A}, {now.day} {now:%B %Y}."]
    if memories:
        lines += ["What you remember about the person:", *(f"- {memory}" for memory in memories)]
    text = "\n".join(lines)
    told = next((message.context for message in reversed(path) if message.context), None)
    return text if text != told else None


def author_of(target: Target, model: ModelInfo) -> str:
    """Who made a reply. Signatures and encrypted reasoning mean something only to the same author."""
    return f"{target.id}/{model.id}"


Reader = Callable[[File, int], Awaitable[list[Block]]]  # with the number of files in the same message


async def turns_of(
    path: list[Message], files: dict[uuid.UUID, File], skills: dict[str, SkillText], read: Reader, author: str
) -> list[UserTurn | ReplyTurn]:
    """The chat so far. `author` names the model being asked: only its own replays are given back to it."""
    old = _old_pictures(path, files)

    async def look(file: File, among: int) -> list[Block]:
        return [Text(OLD_PICTURE.format(file.name))] if file.id in old else await read(file, among)

    turns: list[UserTurn | ReplyTurn] = []
    for message in path:
        if message.role == "assistant":
            if steps := await _steps(message, files, look, author):
                turns.append(ReplyTurn(steps))
            continue
        blocks = await _user_blocks(message, files, skills, look)
        if turns and isinstance(turns[-1], UserTurn):  # the reply in between never came
            turns[-1].blocks.extend(blocks)
        else:
            turns.append(UserTurn(blocks))
    return turns


def _old_pictures(path: list[Message], files: dict[uuid.UUID, File]) -> set[uuid.UUID]:
    """The pictures a model is only told about. Every request takes all others along, and a provider refuses the
    whole chat when they are too many or too large. As many go at once as `fit` lets go of old messages."""
    *earlier, newest = [file_ids(message.parts) for message in path] or [[]]
    shown = dict.fromkeys(file_id for ids in reversed(earlier) for file_id in reversed(ids) if file_id not in newest)
    pictures = [files[file_id] for file_id in shown if file_id in files and files[file_id].kind == "image"]
    sizes = [max(file.size or 0, SMALL_PICTURE) for file in pictures]
    block = int(PICTURES_SENT * BREATHING_ROOM)
    to_drop = -((PICTURES_SENT - sum(sizes)) // block) * block
    old: set[uuid.UUID] = set()
    while to_drop > 0:
        to_drop -= sizes.pop()
        old.add(pictures.pop().id)
    return old


async def _user_blocks(
    message: Message, files: dict[uuid.UUID, File], skills: dict[str, SkillText], read: Reader
) -> list[Block]:
    attached: list[Block] = []
    written: list[str] = []
    among = sum(part["type"] == "file" for part in message.parts)
    for part in message.parts:
        match part["type"]:
            case "file":
                file = files.get(uuid.UUID(str(part["file_id"])))
                attached += await read(file, among) if file else [Text(f"[{part['name']}: this file was deleted]")]
            case "skill" if skill := skills.get(part["name"]):
                attached.append(Text(f'<skill name="{skill.name}">\n{skill.body}\n</skill>'))
            case "quote":
                written.append("\n".join(f"> {line}" for line in part["text"].splitlines()))
            case "text":
                written.append(part["text"])
    if message.context:
        written.append(f"<context>\n{message.context}\n</context>")
    # Some providers refuse an empty text, which is what a picture sent without a word would add.
    return [*attached, Text("\n\n".join(written))] if any(written) else attached


async def _steps(message: Message, files: dict[uuid.UUID, File], read: Reader, author: str) -> list[Step]:
    own = message.replay if message.replay and message.replay["author"] == author else None
    steps: dict[int, Step] = {}
    for index, part in enumerate(message.parts):
        if part["type"] not in ("text", "tool"):
            continue
        step = steps.setdefault(part["step"], Step())
        if part["type"] == "text":
            step.text = "\n\n".join(filter(None, [step.text, part["text"]]))
            continue
        # Another provider's ids can be repeated, or have a form this one refuses.
        call_id = part["id"] if own else f"call_{message.id.hex[:12]}_{index}"
        step.calls.append(ToolCall(call_id, part["name"], part["input"]))
        blocks: list[Block] = [Text(UNFINISHED if part.get("output") is None else part["output"])]
        for about in part.get("files", []):
            if (file := files.get(uuid.UUID(str(about["file_id"])))) and file.kind == "image":
                seen = await read(file, 1)
                # Without its name, as the model saw it right after the call. A file that is gone says so instead.
                blocks += [block for block in seen if isinstance(block, Image)] or seen
        step.outcomes.append(ToolOutcome(call_id, part["name"], blocks, failed=part["status"] != "done"))
    if own:
        for number, replay in enumerate(own["steps"]):
            if replay is not None:
                steps.setdefault(number, Step()).replay = replay
    return [steps[number] for number in sorted(steps)]


def heard(parts: list[dict], turns: list[UserTurn | ReplyTurn]) -> Heard:
    """What a model has read before it calls a tool. `parts` are those of all messages, `turns` what it was sent."""
    return Heard(any(map(_is_from_elsewhere, parts)), "\n".join(_words_of_others(turns)))


def _is_from_elsewhere(part: dict) -> bool:
    if part["type"] != "tool":
        return part["type"] in ("file", "search", "sources")
    if part["name"] == "run_python":
        return bool(part.get("data"))  # the files it used, which can hold the words of anybody
    return part["name"] not in _OF_THEIR_OWN and part.get("output") is not None


def _words_of_others(turns: list[UserTurn | ReplyTurn]) -> Iterator[str]:
    for turn in turns:
        if isinstance(turn, UserTurn):
            yield from _texts(turn.blocks)
            continue
        for step in turn.steps:
            for call, outcome in zip(step.calls, step.outcomes, strict=True):
                if outcome.failed or outcome.name in _ECHOES:
                    continue
                yield from _texts(outcome.blocks)
                if outcome.name == "read_page":  # one that was opened once may be opened again
                    yield str(call.input.get("url"))


def _texts(blocks: list[Block]) -> Iterator[str]:
    return (block.text for block in blocks if isinstance(block, Text | Pdf))


@dataclass(frozen=True, slots=True)
class Fitted:
    turns: list[UserTurn | ReplyTurn]
    left_out: int  # turns the model will not see


def room_for_turns(model: ModelInfo, system: str, tools: list[ToolSpec], context: int | None) -> int | None:
    """Tokens the chat itself may take. None when nobody knows how much this model can read."""
    limit = context or model.context
    if limit is None:
        return None
    reply = min(int(limit * REPLY_SHARE), model.max_output or REPLY_TOKENS, REPLY_TOKENS)
    return limit - reply - tokens.of_text(system) - tokens.of_tools(tools)


def fit(turns: list[UserTurn | ReplyTurn], room: int | None) -> Fitted:
    """Leave out the oldest turns until the rest fits. The newest message and its reply always stay."""
    sizes = [tokens.of_turn(turn) for turn in turns]
    excess = sum(sizes) - room if room is not None else 0
    if excess <= 0:
        return Fitted(turns, 0)
    newest = max((number for number, turn in enumerate(turns) if isinstance(turn, UserTurn)), default=0)
    excess += tokens.of_text(_context_of(turns[:newest]))
    block = max(int(room * BREATHING_ROOM), 1)
    to_drop = -(-excess // block) * block  # rounded up, so the cut stays put for many messages
    dropped = count = 0
    while count < newest and (dropped < to_drop or not isinstance(turns[count], UserTurn)):
        dropped += sizes[count]
        count += 1
    kept = turns[count:]
    if (told := _context_of(turns[:count])) and not _context_of(kept[:1]):
        kept = [UserTurn([Text(told), *kept[0].blocks]), *kept[1:]]
    if dropped < excess and isinstance(kept[-1], ReplyTurn):
        kept = [*kept[:-1], _with_less_results(kept[-1], excess - dropped)]
    return Fitted(kept, count)


def _context_of(turns: list[UserTurn | ReplyTurn]) -> str:
    """The date and the memories as they were told last in these turns. They are told only when they change, so
    they must not go away together with an old message."""
    written = (
        block.text
        for turn in reversed(turns)
        if isinstance(turn, UserTurn)
        for block in reversed(turn.blocks)
        if isinstance(block, Text)
    )
    return next((found.group() for text in written if (found := _CONTEXT.search(text))), "")


def _with_less_results(turn: ReplyTurn, excess: int) -> ReplyTurn:
    """A reply that used many tools can outgrow the model by itself. Its first results go first."""
    steps = []
    for step in turn.steps[:-1]:
        if excess > 0 and step.outcomes:
            before = sum(tokens.of_block(block) for outcome in step.outcomes for block in outcome.blocks)
            outcomes = [
                ToolOutcome(outcome.call_id, outcome.name, [Text(LEFT_OUT)], outcome.failed)
                for outcome in step.outcomes
            ]
            excess -= before - len(outcomes) * tokens.of_text(LEFT_OUT)
            step = replace(step, outcomes=outcomes)
        steps.append(step)
    last = turn.steps[-1]
    return ReplyTurn([*steps, _with_shorter_results(last, excess) if excess > 0 else last])


def _with_shorter_results(step: Step, excess: int) -> Step:
    """The model has just asked for these, so it gets the beginning of each. The longest are cut first."""
    sizes = sorted(tokens.of_block(outcome.blocks[0]) for outcome in step.outcomes)
    room, limit = max(sum(sizes) - excess, 0), 0
    for number, size in enumerate(sizes):
        limit = room // (len(sizes) - number)
        if size > limit:
            break
        room -= size
    outcomes = [
        replace(outcome, blocks=[_beginning(outcome.blocks[0], max(limit, SMALLEST_RESULT)), *outcome.blocks[1:]])
        for outcome in step.outcomes
    ]
    return replace(step, outcomes=outcomes)


def _beginning(text: Text, limit: int) -> Text:
    size, room = tokens.of_text(text.text), limit - tokens.of_text(CUT)
    return text if size <= limit else Text(text.text[: int(len(text.text) * room / size)] + CUT)
