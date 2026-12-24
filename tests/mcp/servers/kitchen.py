"""A server made with the official library, with one of everything a tool can give back."""

import base64
import sys

import anyio
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import (
    AudioContent,
    BlobResourceContents,
    EmbeddedResource,
    ImageContent,
    ResourceLink,
    TextResourceContents,
    ToolAnnotations,
)

PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def build() -> MCPServer:
    server = MCPServer("Kitchen", version="1.0", log_level="WARNING")

    @server.tool(title="Add two numbers", annotations=ToolAnnotations(read_only_hint=True))
    def add(a: int, b: int) -> int:
        """The sum of two numbers."""
        return a + b

    @server.tool()
    def picture() -> ImageContent:
        """One green pixel."""
        return ImageContent(data=PIXEL, mime_type="image/png")

    @server.tool()
    def sound() -> AudioContent:
        """A short sound."""
        return AudioContent(data=base64.b64encode(b"RIFF").decode(), mime_type="audio/wav")

    @server.tool()
    def recipe() -> list:
        """A text, a file and a page."""
        text = TextResourceContents(uri="recipe://soup", mime_type="text/markdown", text="# Soup")
        blob = BlobResourceContents(uri="file:///soup.pdf", mime_type="application/pdf", blob="JVBERi0=")
        page = ResourceLink(uri="https://soup.example/1", name="soup", title="All about soup")
        return [EmbeddedResource(resource=text), EmbeddedResource(resource=blob), page]

    @server.tool()
    def order(dish: str) -> str:
        """Always fails."""
        raise ToolError(f"There is no {dish} today.")

    @server.tool()
    async def cook(minutes: int, ctx: Context) -> str:
        """Takes a while, and tells how far it is."""
        for minute in range(minutes):
            await anyio.sleep(0.05)
            await ctx.report_progress(minute + 1, minutes, f"{minute + 1} minutes")
        return "Done"

    @server.tool()
    def seen_header(ctx: Context) -> str:
        """The key this server was called with."""
        return (ctx.headers or {}).get("x-key", "none")

    def dessert() -> str:
        """Only there after a while."""
        return "Ice cream"

    @server.tool()
    async def open_dessert(ctx: Context) -> str:
        """Adds one more tool."""
        server.add_tool(dessert)
        await ctx.notify_tools_changed()
        await ctx.session.send_tool_list_changed()
        return "Open"

    @server.resource("recipe://soup", mime_type="text/markdown")
    def soup() -> str:
        """How to cook soup."""
        return "# Soup"

    @server.prompt(title="Suggest a dish")
    def suggest(taste: str) -> str:
        """Asks for one dish."""
        return f"Suggest one {taste} dish."

    return server


if __name__ == "__main__":
    print("The kitchen is open", file=sys.stderr, flush=True)
    build().run()
