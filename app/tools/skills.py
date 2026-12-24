"""Loading a skill's instructions and files."""

from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import Identity
from app.models import Skill
from app.services import skills
from app.tools.base import Tool, ToolContext, ToolFailed, ToolResult, ToolScope
from app.tools.web import number_of, one_part, ruled, text_of


async def offer(scope: ToolScope, session: AsyncSession) -> list[Tool]:
    if not await skills.enabled_names(session, scope.me.user_id):
        return []
    tool = Tool(
        name="use_skill",
        title="Using a skill",
        description="Load the instructions of a skill. Do this before you begin with a task that the description of a "
        "skill fits, and then follow them. Returns the instructions and the names of the skill's other files. Give one "
        "of these names as file to read it.",
        schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The name of the skill, as it stands in the list."},
                "file": {"type": "string", "description": "One of its other files. Leave out for the instructions."},
                "part": {"type": "integer", "description": "Which part of a long file. The first one is 1."},
            },
            "required": ["name"],
        },
        run=partial(_use, scope.me),
    )
    return [ruled(scope, tool)]


async def _use(me: Identity, context: ToolContext, given: dict) -> ToolResult:
    name = text_of(given, "name").removeprefix("/")
    async with context.runtime.db.read() as session:
        skill = await skills.find(session, me.user_id, name)
        others = await skills.enabled_names(session, me.user_id)
    if skill is None:
        raise ToolFailed(f"There is no skill named {name}. There are: {', '.join(others)}.")
    if not given.get("file"):
        context.progress(name)
        return ToolResult(_instructions(skill))
    file = text_of(given, "file").removeprefix("./").removeprefix(f"{name}/")
    context.progress(f"{name}, {file}")
    if file.lower() == "skill.md":
        return ToolResult(_instructions(skill))
    if file not in skill.files:
        raise ToolFailed(f"The skill {name} has no file {file}. Its files are: {', '.join(sorted(skill.files))}.")
    return ToolResult(one_part(skill.files[file], number_of(given, "part", 1)))


def _instructions(skill: Skill) -> str:
    if not skill.files:
        return skill.body
    files = "\n".join(f"- {path}" for path in sorted(skill.files))
    return (
        f"{skill.body}\n\n---\nOther files of this skill:\n{files}\n"
        "Read one by giving its name as file. Podium does not run scripts: read them, and do what they do another way."
    )
