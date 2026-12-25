"""Tools from MCP servers. When there are too many to describe, the model gets a tool to find them instead."""

import json
import re
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING

from app.mcp import tools
from app.providers.base import ToolSpec
from app.runs import tokens
from app.tools.base import Tool, ToolContext, ToolFailed, ToolResult, ToolScope

if TYPE_CHECKING:
    from app.mcp.hub import Hub
    from app.models import McpServer

# Tokens that the descriptions of all servers' tools may take together. It should be about 5% of what the
# model can read, but a ToolScope does not know the model. This is 5% of 240,000.
ROOM = 12_000
FOUND = 8  # tools in one answer of find_tools
MOST_WORDS = 20  # that it looks for

FIND = "find_tools"
CALL = "call_tool"


async def offer(scope: ToolScope) -> list[Tool]:
    """The tools of all servers that are ready right now. Nobody waits for the others."""
    hub = scope.runtime.mcp
    offered = [
        _tool(hub, scope.me.user_id, server, definition)
        for server, definitions in await hub.ready(scope.me.user_id)
        if f"mcp:{server.id}" not in scope.off
        for definition in definitions
        if tools.rule_of(server.rules, tools.entry(definition, tools.target_of(server)))[0] != "off"
    ]
    offered = [tool for tool in offered if tool.name not in scope.off]
    if tokens.of_tools([ToolSpec(tool.name, tool.description, tool.schema) for tool in offered]) <= ROOM:
        return offered
    shelf = _Shelf({tool.name: tool for tool in offered})
    return [shelf.find_tools(), shelf.call_tool()]


def _tool(hub: "Hub", user_id: str, server: "McpServer", definition: dict) -> Tool:
    entry = tools.entry(definition, tools.target_of(server))

    async def run(context: ToolContext, arguments: dict) -> ToolResult:
        rule = await hub.rule(user_id, server.id, entry)  # the person may have changed it since the reply began
        if rule == "off":
            raise ToolFailed("The person has turned this tool off.")
        if rule == "ask" and tool.rule == "allow":
            await context.ask_for(replace(tool, rule="ask"))
        raw = await hub.call(user_id, server.id, entry, arguments, context.progress)
        return await tools.result_of(raw, context)

    tool = Tool(
        name=tools.model_name(server.name, entry["name"]),
        title=entry["title"],
        description=entry["description"],
        schema=definition["inputSchema"],
        run=run,
        rule=tools.rule_of(server.rules, entry)[0],
        version=entry["version"],
        server={"id": str(server.id), "name": server.name},
        allow_always=partial(hub.allow, user_id, server.id, entry),
    )
    return tool


@dataclass(frozen=True, slots=True)
class _Shelf:
    """More tools than a model should read about at once: it looks for one, and calls it by its name."""

    tools: dict[str, Tool]  # by name

    def find_tools(self) -> Tool:
        servers = sorted({tool.server["name"] for tool in self.tools.values()})
        return Tool(
            name=FIND,
            title="Looking for a tool",
            description=(
                f"Finds tools of the servers the person has connected: {', '.join(servers)}. Use it whenever one of "
                f"them could help. It gives back names, descriptions and input schemas. Then use {CALL}."
            ),
            schema=_schema(query={"type": "string", "description": "A few words about what the tool should do"}),
            run=self._find,
        )

    def call_tool(self) -> Tool:
        """Its rule is "allow", because it asks by itself, for the tool that is really meant."""
        return Tool(
            name=CALL,
            title="Using a tool",
            description=f"Calls a tool that {FIND} has found. The arguments have to fit the tool's input schema.",
            schema=_schema(
                name={"type": "string", "description": f"The name as {FIND} gave it"},
                arguments={"type": "object", "description": "The input of the tool"},
            ),
            run=self._call,
        )

    async def _find(self, _context: ToolContext, arguments: dict) -> ToolResult:
        # A word in a tool's name says more about it than one in its description.
        words = {name: (_words(f"{name} {tool.title}"), _words(tool.description)) for name, tool in self.tools.items()}
        points = dict.fromkeys(self.tools, 0.0)
        for word in sorted(_words(str(arguments.get("query", ""))))[:MOST_WORDS]:
            fits = {name: 3 * _has(named, word) + _has(told, word) for name, (named, told) in words.items()}
            for name, fit in fits.items():
                points[name] += fit and fit / sum(fits.values())  # a word that fits everything says nothing
        best = sorted((name for name in points if points[name]), key=lambda name: (-points[name], name))[:FOUND]
        if not best:
            names = "\n".join(sorted(self.tools))
            return ToolResult(f"No tool fits these words. Search again with words from one of these names:\n{names}")
        return ToolResult("\n\n".join(_described(self.tools[name]) for name in best))

    async def _call(self, context: ToolContext, call: dict) -> ToolResult:
        tool, arguments = self.tools.get(str(call.get("name"))), call.get("arguments", {})
        if tool is None:
            raise ToolFailed(f"There is no tool named {call.get('name')}. Look for one with {FIND}.")
        if not isinstance(arguments, dict):
            raise ToolFailed("The arguments have to be an object that fits the tool's input schema.")
        await context.ask_for(tool)
        return await tool.run(context, arguments)


def _schema(**properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties)}


def _described(tool: Tool) -> str:
    return f"{tool.name}\n{tool.description}\nInput schema: {json.dumps(tool.schema, ensure_ascii=False)}"


def _words(text: str) -> set[str]:
    """In small letters, and "readFile" is two of them."""
    return set(re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).lower()))


def _has(words: set[str], wanted: str) -> bool:
    """Also "issues" for "issue", and the other way round."""
    return any(
        word == wanted or (min(len(word), len(wanted)) > 3 and (word.startswith(wanted) or wanted.startswith(word)))
        for word in words
    )
