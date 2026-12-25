"""The tools a reply can use. Each area of Podium offers its own."""

from app.tools import chats, files, memory, pictures, python, servers, skills, web
from app.tools.base import Tool, ToolScope, ToolSource

BUILT_IN: list[ToolSource] = [area.offer for area in (web, files, chats, memory, skills, pictures, python)]


async def tools_for(scope: ToolScope) -> list[Tool]:
    """Everything the model may call, in a fixed order: a changed order would empty the provider's cache."""
    async with scope.runtime.db.read() as session:
        tools = [tool for offer in BUILT_IN for tool in await offer(scope, session)]
    tools += await servers.offer(scope)
    wanted = [tool for tool in tools if tool.name not in scope.off]
    return sorted(wanted, key=lambda tool: (tool.server is not None, tool.name))
