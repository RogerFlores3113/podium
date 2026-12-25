"""Reads the chats of a ChatGPT export.

There a chat is a tree of nodes, and one reply is a chain of them: thoughts, a tool call, its result,
the answer. Here a reply is one message, so each chain becomes one. Nobody documents the format and it
keeps changing: every field is optional, and what is unknown is passed over without losing the rest.
"""

import json
import mimetypes
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from app.runs.parts import FilePart, Link, MessageStatus, ModelUsed, SourcesPart, TextPart
from app.services.exports import (
    ChatRecord,
    FileRecord,
    LibraryRecord,
    MemoryRecord,
    MessageRecord,
    ReplyParts,
    as_dict,
    as_dicts,
    as_text,
    made_up_id,
    pages_in,
)
from app.services.files import kind_of

APP = "ChatGPT"
LONG_AGO = datetime.min.replace(tzinfo=UTC)

_ASSET = re.compile(r"file[-_][A-Za-z0-9]+")  # how the zip and the messages name the same picture
_MARK = re.compile("\ue200(\\w+)\ue202?(.*?)\ue201", re.DOTALL)  # around citations and names of things
_OLD_MARK = re.compile("\u3010\\d+(?::\\d+)?\u2020.*?\u3011")
_PRIVATE = re.compile("[\ue200-\ue2ff]")


class Reader:
    """Reads one chat after the other, and collects what ChatGPT had been told about the person."""

    def __init__(self, names: Iterable[str]):
        """`names`: of the files in the zip."""
        found = ((_ASSET.match(PurePosixPath(name).name), name) for name in names)
        self._paths = {asset[0]: name for asset, name in found if asset}
        self._instructions: tuple[datetime, dict] = (LONG_AGO, {})
        self._memories: tuple[datetime, list[str]] = (LONG_AGO, [])
        self._notes: list[str] = []

    def chat(self, raw: dict) -> ChatRecord:
        nodes = {id: node for id, node in as_dict(raw.get("mapping")).items() if isinstance(node, dict)}
        folded = _Folded(nodes, self._paths, as_text(raw.get("default_model_slug")))
        id = as_text(raw.get("conversation_id") or raw.get("id")) or made_up_id(raw)
        chat = ChatRecord(
            id=id,
            origin=f"chatgpt:{id}",
            title=as_text(raw.get("title")) or None,
            leaf=folded.message_at(raw.get("current_node")),
            created_at=raw.get("create_time"),
            updated_at=raw.get("update_time"),
            messages=list(folded.messages.values()),
            files=list(folded.files.values()),
        )
        chat.pinned_at = (chat.updated_at or chat.created_at) if raw.get("is_starred") else None
        chat.archived_at = (chat.updated_at or chat.created_at) if raw.get("is_archived") else None
        for node in nodes.values():
            self._learn(as_dict(node.get("message")), chat.updated_at or chat.created_at or LONG_AGO)
        return chat

    def library(self) -> LibraryRecord:
        """What the chats read so far say about the person. The newest one is right."""
        memories = self._memories[1] or list(dict.fromkeys(self._notes))
        return LibraryRecord(settings=self._instructions[1], memories=[MemoryRecord(content=text) for text in memories])

    def _learn(self, message: dict, moment: datetime) -> None:
        content, about = as_dict(message.get("content")), as_dict(message.get("metadata"))
        match content.get("content_type"):
            case "user_editable_context" if moment >= self._instructions[0]:
                self._instructions = (moment, _instructions(content, about))
            case "model_editable_context" if moment >= self._memories[0]:
                if memories := _numbered(as_text(content.get("model_set_context"))):
                    self._memories = (moment, memories)
        if message.get("recipient") == "bio" and (note := _words(content).strip()):
            self._notes.append(note)


def _instructions(content: dict, about: dict) -> dict:
    """The two fields of ChatGPT's custom instructions, under the names they have in Podium's settings."""
    given = as_dict(about.get("user_context_message_data"))
    texts = {
        "about": given.get("about_user_message") or _inner(content.get("user_profile")),
        "instructions": given.get("about_model_message") or _inner(content.get("user_instructions")),
    }
    return {name: text for name, text in texts.items() if text and isinstance(text, str)}


def _inner(text: Any) -> str:
    """ChatGPT wraps what the person wrote into a sentence for the model and three backticks."""
    fenced = re.search(r"```(.*)```", as_text(text), re.DOTALL)
    return (fenced[1] if fenced else as_text(text)).strip()


def _numbered(text: str) -> list[str]:
    """The entries of "1. [2025-01-02]. Has two cats." and so on."""
    entries = re.split(r"(?m)^\s*\d+\.\s+(?:\[\d{4}-\d{2}-\d{2}\]\.?\s*)?", text)
    return [entry.strip() for entry in entries if entry.strip()]


# ---- from nodes to messages ----


@dataclass(frozen=True, slots=True)
class _Said:
    """A node with something in it that the person could see."""

    id: str
    role: str  # user | assistant | tool
    tool: str  # the one that is called or that answers. Empty for words to the person.
    content: dict
    about: dict
    words: str
    pictures: list[str]
    pages: list[Link]
    at: Any
    status: str

    @property
    def kind(self) -> str:
        return as_text(self.content.get("content_type"))

    @property
    def ending(self) -> str:
        return as_text(as_dict(self.about.get("finish_details")).get("type"))


def _said(id: str, node: dict) -> _Said | None:
    message = as_dict(node.get("message"))
    author, content, about = (as_dict(message.get(name)) for name in ("author", "content", "metadata"))
    role, recipient = author.get("role"), message.get("recipient")
    if role not in ("user", "assistant", "tool"):
        return None
    references = ("content_references", "citations", "search_result_groups", "_cite_metadata")
    pages = pages_in([content, *(about.get(name) for name in references)])
    # A tool result often counts as hidden, but the pages it found were shown.
    hidden = about.get("is_visually_hidden_from_conversation") or (message.get("weight") == 0 and role != "tool")
    if hidden and not (role == "tool" and pages):
        return None
    words, pictures = _words(content), _pictures(content, about)
    if role == "user" and not (words or pictures or about.get("attachments")):
        words = _unknown(content)
    if not (words.strip() or pictures or pages or (role == "user" and about.get("attachments"))):
        return None
    called = recipient if role == "assistant" and recipient != "all" else author.get("name") if role == "tool" else ""
    return _Said(
        id=id,
        role=role,
        tool=as_text(called) or ("tool" if role == "tool" else ""),
        content=content,
        about=about,
        words=words,
        pictures=pictures,
        pages=list(pages.values()),
        at=message.get("create_time"),
        status=as_text(message.get("status")),
    )


def _words(content: dict) -> str:
    """The text in any kind of content, also in one that is new."""
    if content.get("content_type") == "thoughts":
        return "\n\n".join(map(_thought, as_dicts(content.get("thoughts"))))
    if isinstance(content.get("parts"), list):
        parts = (part if isinstance(part, str) else as_text(as_dict(part).get("text")) for part in content["parts"])
        return "\n\n".join(filter(None, parts))
    return next((content[name] for name in ("text", "result", "content") if isinstance(content.get(name), str)), "")


def _thought(thought: dict) -> str:
    summary, detail = as_text(thought.get("summary")), as_text(thought.get("content"))
    return "\n\n".join(filter(None, [f"**{summary}**" if summary else "", detail]))


def _unknown(content: dict) -> str:
    """Without this line the replies before and after an unreadable message would run into each other."""
    kind = as_text(content.get("content_type"))
    if kind in ("", "text", "multimodal_text", "user_editable_context", "model_editable_context"):
        return ""
    return f"[This part of the message could not be imported: {kind}]"


def _pictures(content: dict, about: dict) -> list[str]:
    """Pictures in a message, on a screen the model looked at, and from a program it ran."""
    shown = [part for part in as_dicts(content.get("parts")) if part.get("content_type") == "image_asset_pointer"]
    drawn = as_dicts(as_dict(about.get("aggregate_result")).get("messages"))
    addresses = [picture.get("asset_pointer") for picture in [*shown, as_dict(content.get("screenshot"))]]
    addresses += [picture.get("image_url") for picture in drawn]
    return list(dict.fromkeys(filter(None, map(_asset, addresses))))


def _asset(address: Any) -> str:
    """From "file-service://file-Abc123" or "sediment://file_0000abc"."""
    found = _ASSET.search(as_text(address).rpartition("://")[2])
    return found[0] if found else ""


def _family(nodes: dict[str, dict]) -> tuple[dict[str, str], dict[str, list[str]]]:
    """The parent and the children of each node. Both sides name the other, and either can be missing."""
    parents: dict[str, str] = {}
    children: dict[str, list[str]] = {id: [] for id in nodes}
    pairs = [(id, child) for id, node in nodes.items() for child in node.get("children") or []]
    pairs += [(node.get("parent"), id) for id, node in nodes.items()]
    for parent, child in pairs:
        if as_text(parent) in nodes and as_text(child) in nodes and child not in parents:
            parents[child] = parent
            children[parent].append(child)
    return parents, children


class _Folded:
    """The messages of one chat, made from its nodes."""

    def __init__(self, nodes: dict[str, dict], paths: dict[str, str], usual_model: str):
        self.messages: dict[str, MessageRecord] = {}
        self.files: dict[str, FileRecord] = {}
        self._paths = paths
        self._usual_model = usual_model
        self._said = {id: said for id, node in nodes.items() if (said := _said(id, node))}
        self._parents, children = _family(nodes)
        self._below = self._without_hidden(children)
        self._home: dict[str, str | None] = {}  # the message each node ended up in
        self._fold()

    def message_at(self, node: Any) -> str | None:
        """Where the person was when the chat was exported. A hidden node counts as the last visible one above."""
        passed = set()
        while as_text(node) and node not in self._home and node not in passed:
            passed.add(node)
            node = self._parents.get(node)
        return node if as_text(node) in self.messages else self._home.get(as_text(node))

    def _without_hidden(self, children: dict[str, list[str]]) -> dict[str | None, list[_Said]]:
        """The same tree with only the nodes that show something."""
        below: dict[str | None, list[_Said]] = defaultdict(list)
        roots = [id for id in children if id not in self._parents]
        waiting = [(id, None) for id in reversed([*roots, *children])]  # all of them, in case they form a circle
        passed = set()
        while waiting:
            id, above = waiting.pop()
            if id in passed:
                continue
            passed.add(id)
            if said := self._said.get(id):
                below[above].append(said)
                above = id
            waiting += [(child, above) for child in reversed(children[id])]
        return below

    def _fold(self) -> None:
        """Goes down every branch. `chain` is the reply that began above and is not over yet."""
        waiting = [(said, None, ()) for said in reversed(self._below[None])]
        while waiting:
            said, above, chain = waiting.pop()
            if said.role == "user":
                above, chain = self._close(chain, above), ()
                self.messages[said.id] = self._question(said, above)
                self._home[said.id] = above = said.id
            else:
                chain = (*chain, said)
                if not self._below[said.id]:
                    self._close(chain, above)
            waiting += [(child, above, chain) for child in reversed(self._below[said.id])]

    def _close(self, chain: tuple[_Said, ...], above: str | None) -> str | None:
        """Make a reply of the chain and return what the next message follows.

        The last node names the reply. If it goes on in a later export, that is another version of it.
        """
        if not chain:
            return above
        last = chain[-1].id
        if last not in self.messages:
            reply = self._reply(chain, above)
            if reply.parts:
                self.messages[last] = reply
        home = last if last in self.messages else above
        for said in chain:
            self._home.setdefault(said.id, home)
        return home

    def _question(self, said: _Said, above: str | None) -> MessageRecord:
        attachments = [(as_text(file.get("id")), file) for file in as_dicts(said.about.get("attachments"))]
        attached = {_asset(id) or id: file for id, file in attachments if id}
        files = [self._file(id, attached.get(id)) for id in dict.fromkeys([*said.pictures, *attached])]
        words = _without_marks(said)
        return MessageRecord(
            id=said.id,
            parent=above,
            role="user",
            parts=[*files, *([TextPart(text=words)] if words.strip() else [])],
            created_at=said.at,
            finished_at=said.at,
        )

    def _reply(self, chain: tuple[_Said, ...], above: str | None) -> MessageRecord:
        made = ReplyParts()
        pages: dict[str, Link] = {}
        cut = False
        for said in chain:
            _add(made, said, cut)
            for picture in said.pictures:
                made.show(self._file(picture, None))
            if said.role == "assistant":
                pages |= {link.url: link for link in said.pages}
            cut = said.ending == "max_tokens"
        if pages:
            made.show(SourcesPart(items=list(pages.values())))
        slugs = (as_text(said.about.get("model_slug")) for said in reversed(chain))
        model = next(filter(None, slugs), self._usual_model)
        return MessageRecord(
            id=chain[-1].id,
            parent=above,
            role="assistant",
            status=_status(chain[-1]),
            parts=made.parts,
            model=ModelUsed(id=model, name=model, connection=APP) if model else None,
            created_at=chain[0].at,
            finished_at=chain[-1].at,
        )

    def _file(self, id: str, about: dict | None) -> FilePart:
        """The same picture in several messages is one file. Without a description it was made by the model."""
        path, about = self._paths.get(id), about or {}
        name = as_text(about.get("name")) or f"picture{PurePosixPath(path or '').suffix or '.png'}"
        mime = as_text(about.get("mime_type") or about.get("mimeType")) or mimetypes.guess_type(name)[0] or "image/png"
        size = about.get("size")
        key = uuid.uuid5(uuid.NAMESPACE_URL, f"chatgpt:{id}")
        self.files.setdefault(id, FileRecord(id=str(key), name=name, mime=mime, path=path))
        return FilePart(
            file_id=key, name=name, mime=mime, kind=kind_of(mime), size=size if isinstance(size, int) else 0
        )


def _add(made: ReplyParts, said: _Said, cut: bool) -> None:
    if said.role == "tool":
        made.result(said.tool, said.words, failed=said.kind == "system_error", sources=said.pages)
    elif said.tool:
        _add_call(made, said)
    elif said.kind == "thoughts":
        made.think(said.words)
    elif said.kind == "reasoning_recap":
        _add_time(made, said.about.get("finished_duration_sec"))
    elif said.kind == "code":
        language = as_text(said.content.get("language"))
        made.document(said.words, language if language not in ("", "unknown") else "text")
    else:
        made.say(_without_marks(said), goes_on=cut)


def _add_call(made: ReplyParts, said: _Said) -> None:
    input = _input(said)
    document = input.pop("content", None) if said.tool.startswith("canmore.create") else None
    made.call(said.tool, input)
    if isinstance(document, str):  # it stood beside the chat in ChatGPT
        kind = as_text(input.get("type"))
        made.document(document, kind.removeprefix("code/") if kind.startswith("code/") else "")


def _input(said: _Said) -> dict:
    try:
        value = json.loads(said.words)
    except ValueError:
        value = None
    return value if isinstance(value, dict) else {"code" if said.kind == "code" else "text": said.words}


def _add_time(made: ReplyParts, seconds: Any) -> None:
    thinking = next((part for part in reversed(made.parts) if part.type == "reasoning"), None)
    if thinking and isinstance(seconds, int | float):
        thinking.ms = round(seconds * 1000)


def _status(last: _Said) -> MessageStatus:
    if last.status == "finished_partial_completion" or last.ending == "interrupted":
        return "stopped"
    return "interrupted" if last.status == "in_progress" else "complete"


def _without_marks(said: _Said) -> str:
    """ChatGPT puts citations and names into its text as marks that only its own page can show."""
    text = said.words
    for reference in as_dicts(said.about.get("content_references")):
        mark = as_text(reference.get("matched_text"))
        if _PRIVATE.search(mark) or "\u3010" in mark:  # others match plain text, one kind even a single space
            text = text.replace(mark, as_text(reference.get("alt")))
    text = _OLD_MARK.sub("", _MARK.sub(_name_in, text))
    return _PRIVATE.sub("", text)


def _name_in(mark: re.Match) -> str:
    """The words inside a mark, where they are part of the sentence."""
    kind, inside = mark[1], mark[2]
    if kind == "url":
        return inside.split("\ue202")[0]
    if kind != "entity":
        return ""
    try:
        return as_text(json.loads(inside)[1])
    except (ValueError, LookupError, TypeError):
        return ""
