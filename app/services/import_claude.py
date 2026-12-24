"""Reads the chats, projects and memories of a Claude export.

A message there is a list of blocks much like Podium's parts. Newer files say which message follows which.
Older ones are a plain line. Nobody documents the format, so every field is optional and what is unknown
is passed over without losing the rest.
"""

import mimetypes
import re
import uuid
from pathlib import PurePosixPath
from typing import Any

from app.runs.parts import FilePart, ModelUsed, SourcesPart, TextPart
from app.services.exports import (
    ChatRecord,
    FileRecord,
    LibraryRecord,
    MemoryRecord,
    MessageRecord,
    ProjectRecord,
    ReplyParts,
    as_dict,
    as_dicts,
    as_moment,
    as_text,
    made_up_id,
    pages_in,
)
from app.services.files import kind_of

APP = "Claude"

ARTIFACTS = {  # the language of a code block that shows the same thing. Prose has none.
    "text/markdown": "",
    "text/html": "html",
    "image/svg+xml": "svg",
    "application/vnd.ant.mermaid": "mermaid",
    "application/vnd.ant.react": "jsx",
}


def chat(raw: dict) -> ChatRecord:
    id = as_text(raw.get("uuid")) or made_up_id(raw)
    files: list[FileRecord] = []
    messages = []
    for number, said in enumerate(as_dicts(raw.get("chat_messages"))):
        said = said | {"uuid": as_text(said.get("uuid")) or _id(id, number)}
        if said.get("sender") == "human":
            messages.append(_question(said, files))
        elif said.get("sender") == "assistant":
            messages.append(_reply(said, as_text(raw.get("model"))))
    messages, leaf = _connected(messages, as_text(raw.get("current_leaf_message_uuid")))
    return ChatRecord(
        id=id,
        origin=f"claude:{id}",
        title=as_text(raw.get("name")) or None,
        project=as_text(as_dict(raw.get("project")).get("uuid")) or None,
        leaf=leaf,
        created_at=raw.get("created_at"),
        updated_at=raw.get("updated_at"),
        messages=messages,
        files=files,
    )


def _question(said: dict, files: list[FileRecord]) -> MessageRecord:
    attached = _files_of(said)
    files += attached
    return _message(said, "user", [*map(_as_part, attached), *_words(said)])


def _words(said: dict) -> list[TextPart]:
    """Older files have only `text`, newer ones say the same in blocks as well."""
    blocks = [text for block in as_dicts(said.get("content")) if (text := as_text(block.get("text"))).strip()]
    text = "\n\n".join(blocks) or as_text(said.get("text"))
    return [TextPart(text=text)] if text.strip() else []


def _reply(said: dict, model: str) -> MessageRecord:
    made = ReplyParts()
    blocks = as_dicts(said.get("content"))
    for block in blocks:
        _add(made, block)
    if not made.parts:
        made.say(as_text(said.get("text")))
    if pages := pages_in([block.get("citations") for block in blocks]):
        made.show(SourcesPart(items=list(pages.values())))
    reply = _message(said, "assistant", made.parts)
    reply.model = ModelUsed(id=model, name=model, connection=APP) if model else ModelUsed(id="claude", name=APP)
    return reply


def _message(said: dict, role: str, parts: list) -> MessageRecord:
    return MessageRecord(
        id=said["uuid"],
        parent=as_text(said.get("parent_message_uuid")) or None,
        role=role,
        parts=parts,
        created_at=said.get("created_at"),
        finished_at=said.get("updated_at"),
    )


def _connected(messages: list[MessageRecord], leaf: str) -> tuple[list[MessageRecord], str | None]:
    """The messages with something in them, each below the last one of its branch, and which of them was shown last."""
    if not any(message.parent for message in messages):
        _connect_in_line(messages)
    parents = {message.id: message.parent for message in messages}
    kept = [message for message in messages if message.parts]
    ids = {message.id for message in kept}

    def nearest(id: str | None) -> str | None:
        """This message, or else the first one above it that was kept."""
        passed = set()
        while id and id not in ids and id not in passed:
            passed.add(id)
            id = parents.get(id)
        return id if id in ids else None

    for message in kept:
        message.parent = nearest(message.parent)
    return kept, nearest(leaf)


def _connect_in_line(messages: list[MessageRecord]) -> None:
    """Where the file does not say it: an answer right after an answer is another version of it."""
    last = None
    for message in messages:
        if last:
            message.parent = last.parent if last.role == message.role == "assistant" else last.id
        last = message


# ---- blocks ----


def _add(made: ReplyParts, block: dict) -> None:
    name = as_text(block.get("name")) or "tool"
    match block.get("type"):
        case "thinking":
            summaries = (as_text(summary.get("summary")) for summary in as_dicts(block.get("summaries")))
            made.think(as_text(block.get("thinking")) or "\n\n".join(filter(None, summaries)), _duration(block))
        case "tool_use":
            _add_call(made, name, dict(as_dict(block.get("input"))), as_text(block.get("id")))
        case "tool_result":
            content, id = block.get("content"), as_text(block.get("tool_use_id"))
            pages = pages_in(content).values()
            made.result(name, _output(content), id, failed=block.get("is_error") is True, sources=pages)
        case _:
            made.say(as_text(block.get("text")))


def _duration(block: dict) -> int | None:
    began, ended = as_moment(block.get("start_timestamp")), as_moment(block.get("stop_timestamp"))
    return round((ended - began).total_seconds() * 1000) if began and ended and ended >= began else None


def _add_call(made: ReplyParts, name: str, input: dict, id: str) -> None:
    """An artifact or a new file stood beside the chat in Claude. Here it is text in the reply, once."""
    text, language = "", ""
    if name == "artifacts":
        text = as_text(input.pop("content", ""))
        language = ARTIFACTS.get(as_text(input.get("type")), as_text(input.get("language")) or "text")
    elif name == "create_file":
        text = as_text(input.pop("file_text", ""))
        ending = PurePosixPath(as_text(input.get("path"))).suffix.removeprefix(".")
        language = "" if ending == "md" else ending or "text"
    made.call(name, input, id)
    made.document(text, language)


def _output(content: Any) -> str:
    if isinstance(content, str):
        return content
    blocks = ([as_text(block.get(name)) for name in ("title", "url", "text")] for block in as_dicts(content))
    return "\n\n".join(filter(None, ("\n".join(filter(None, block)) for block in blocks)))


# ---- files ----


def _files_of(said: dict) -> list[FileRecord]:
    """An export has the words Claude read from a document, and of everything else only the name."""
    read = [(as_text(file.get("file_name")), file) for file in as_dicts(said.get("attachments"))]
    named = {as_text(file.get("file_name")) for file in as_dicts(said.get("files"))} - {name for name, _ in read}
    found = [(_text_name(name), as_text(file.get("extracted_content"))) for name, file in read]
    found += [(name, None) for name in sorted(filter(None, named))]
    return [
        FileRecord(id=_id(said.get("uuid"), number), name=name, mime=mimetypes.guess_type(name)[0] or "", text=text)
        for number, (name, text) in enumerate(found)
    ]


def _text_name(name: str) -> str:
    if not name:
        return "Pasted text.txt"
    return name if kind_of(mimetypes.guess_type(name)[0] or "") == "text" else f"{name}.txt"


def _id(*of: Any) -> str:
    """The same for the same file in every export."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "/".join(["claude", *map(str, of)])))


def _as_part(file: FileRecord) -> FilePart:
    size = len((file.text or "").encode(errors="replace"))
    return FilePart(file_id=uuid.UUID(file.id), name=file.name, mime=file.mime, kind=kind_of(file.mime), size=size)


# ---- projects and memories ----


def library(projects: list, memories: list) -> LibraryRecord:
    """What stands beside the chats. The example project that every account has is left out."""
    known = {id: project for project in as_dicts(projects) if (id := as_text(project.get("uuid")))}
    return LibraryRecord(
        projects=[_project(id, project) for id, project in known.items() if not project.get("is_starter_project")],
        memories=[memory for told in as_dicts(memories) for memory in _memories(told, known)],
    )


def _project(id: str, raw: dict) -> ProjectRecord:
    docs = [doc for doc in as_dicts(raw.get("docs")) if as_text(doc.get("content"))]
    return ProjectRecord(
        id=id,
        name=as_text(raw.get("name")) or "Project",
        instructions=as_text(raw.get("prompt_template")),
        created_at=raw.get("created_at"),
        updated_at=raw.get("updated_at"),
        files=[
            FileRecord(
                id=as_text(doc.get("uuid")) or _id(id, number),
                name=_text_name(as_text(doc.get("filename"))),
                text=doc["content"],
                created_at=doc.get("created_at"),
            )
            for number, doc in enumerate(docs)
        ],
    )


def _memories(raw: dict, projects: dict[str, dict]) -> list[MemoryRecord]:
    found = [MemoryRecord(content=text) for text in _statements(as_text(raw.get("conversations_memory")), "")]
    for id, text in as_dict(raw.get("project_memories")).items():
        statements = _statements(as_text(text), as_text(projects.get(id, {}).get("name")))
        found += [MemoryRecord(content=statement, category="context") for statement in statements]
    return found


def _statements(text: str, about: str) -> list[str]:
    """Claude keeps one long text. Each paragraph becomes a memory, with its heading to say what it is about."""
    heading, found = "", []
    for paragraph in filter(None, map(str.strip, text.split("\n\n"))):
        if title := re.fullmatch(r"#+ +(.+)|\*\*(.+?):?\*\*:?", paragraph):
            heading = title[1] or title[2]
            continue
        subject = f"{about}, {heading[:1].lower()}{heading[1:]}" if about and heading else about or heading
        found.append(f"{subject}: {paragraph}" if subject else paragraph)
    return found
