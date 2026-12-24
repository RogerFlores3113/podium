"""A server's tools, made fit for a model: their names, their rules, and what their results turn into."""

import base64
import hashlib
import json
import mimetypes
import re
from typing import Literal

from app.models import McpServer
from app.providers.base import Image, Source
from app.services import extract, files
from app.tools.base import ToolContext, ToolResult

LONGEST_NAME = 64  # characters. Some providers refuse the whole request for a longer one.

Rule = Literal["ask", "allow", "off"]


def model_name(server: str, tool: str) -> str:
    """What the model calls the tool by. No two tools share a name, whichever servers a person has.

    A name that had to be changed carries a mark made from both parts. So does one where the two parts
    could be cut apart in another place, or where the tool's own name ends like a mark.
    """
    name = f"{server}__{tool}"
    clear = "__" not in server and not server.endswith("_") and not re.search(r"^_|_[0-9a-f]{8}$", tool)
    if clear and re.fullmatch(rf"[A-Za-z_][A-Za-z0-9_-]{{0,{LONGEST_NAME - 1}}}", name):
        return name
    mark = hashlib.sha256(f"{server}\0{tool}".encode()).hexdigest()[:8]
    plain = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{server[:30]}__{tool}")
    plain = re.sub(r"^(?![A-Za-z_])", "_", plain)  # Gemini refuses a digit or a dash at the beginning
    return f"{plain[: LONGEST_NAME - 9]}_{mark}"


def target_of(server: McpServer) -> str:
    """Stands for which server it is. It changes when the server gets another command or address, or is added anew."""
    seen = [str(server.id), server.command, server.args, server.cwd, server.url]
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def entry(definition: dict, target: str) -> dict:
    """What Podium keeps about a tool, so that the settings can show it while its server is off.

    `target` stands for what the server is, see target_of. A yes to a tool is one to this server's tool.
    """
    hints = definition.get("annotations") or {}
    return {
        "name": definition["name"],
        "title": definition.get("title") or hints.get("title") or definition["name"],
        "description": definition.get("description") or "",
        "read_only": bool(hints.get("readOnlyHint")),
        "version": _fingerprint(definition, target),
    }


def _fingerprint(definition: dict, target: str) -> str:
    """Stands for everything the person and the model go by. A tool could turn into another one overnight."""
    seen = [target, *(definition.get(key) for key in ("name", "title", "description", "inputSchema", "annotations"))]
    return hashlib.sha256(json.dumps(seen, sort_keys=True).encode()).hexdigest()


def rule_of(rules: dict, tool: dict) -> tuple[Rule, bool]:
    """The rule for a tool, and whether "Always allow" ended because the tool changed. Takes an `entry`."""
    kept = rules.get(tool["name"], {})
    match kept.get("rule"):
        case "off":
            return "off", False
        case "allow" if kept["version"] == tool["version"]:
            return "allow", False
        case "allow":
            return "ask", True
    return "ask", False


def with_rule(rules: dict, tool: dict, rule: Rule) -> dict:
    """The rules, with one more for the tool as it is in this `entry`."""
    others = {name: kept for name, kept in rules.items() if name != tool["name"]}
    return others if rule == "ask" else others | {tool["name"]: {"rule": rule, "version": tool["version"]}}


async def result_of(raw: dict, context: ToolContext) -> ToolResult:
    """What a server gave back, as text and pictures for the model and files for the person."""
    texts, result = [], ToolResult("", failed=bool(raw.get("isError")))
    for block in raw.get("content") or []:
        match block:
            case {"type": "text", "text": text}:
                texts.append(text)
            case {"type": "image", "data": data, "mimeType": mime}:
                texts.append(await _keep(result, context, "picture", mime, data))
            case {"type": "audio", "data": data, "mimeType": mime}:
                texts.append(await _keep(result, context, "audio", mime, data))
            case {"type": "resource", "resource": {"uri": uri, "text": text}}:
                texts.append(f"[{uri}]\n{text}")
            case {"type": "resource", "resource": {"uri": uri, "blob": data} as resource}:
                mime = resource.get("mimeType") or "application/octet-stream"
                texts.append(await _keep(result, context, uri.rstrip("/").rpartition("/")[2] or "file", mime, data))
            case {"type": "resource_link", "uri": uri, "name": name}:
                title = block.get("title") or name
                texts.append(f"{title}: {uri}\n{block.get('description') or ''}".strip())
                if uri.startswith(("https://", "http://")):
                    result.sources.append(Source(uri, title))
    if not texts and raw.get("structuredContent") is not None:
        texts.append(json.dumps(raw["structuredContent"], ensure_ascii=False))
    result.text = "\n\n".join(texts) or "The tool gave nothing back."
    return result


async def _keep(result: ToolResult, context: ToolContext, name: str, mime: str, encoded: str) -> str:
    """Keeps a file with the chat, and gives the line that tells the model about it."""
    data = base64.b64decode(encoded)
    kind, found = extract.recognise(data, name)
    if "image" in (kind, files.kind_of(mime)):  # some servers call every picture a PNG
        mime = found
    if "." not in name:
        name += ".wav" if mime == "audio/wav" else mimetypes.guess_extension(mime) or ""  # Python knows x-wav only
    file = await files.keep(context.runtime, context.user_id, context.chat_id, name[-200:], mime, data)
    result.files.append(file)
    if file.kind == "image":
        result.images.append(Image(data, mime))
        return f"[{file.name}]"
    return f"[{file.name}: a file for the person, kept with this chat]"
