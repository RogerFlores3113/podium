"""The tools a reply can use. Each area of Podium offers its own."""

from app.tools import chats, files, memory, python, servers, skills, web
from app.tools.base import Tool, ToolScope, ToolSource

SOURCES: list[ToolSource] = [area.offer for area in (web, files, chats, memory, skills, python, servers)]


async def tools_for(scope: ToolScope) -> list[Tool]:
    """Everything the model may call, in a fixed order: a changed order would empty the provider's cache."""
    tools = [tool for source in SOURCES for tool in await source(scope) if tool.name not in scope.off]
    return sorted(tools, key=lambda tool: (tool.server is not None, tool.name))
