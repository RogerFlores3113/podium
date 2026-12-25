"""What sets one provider apart from another that speaks the same protocol.

The adapters hold the protocol, and these records hold the differences, by the id of the preset. A provider
without a record takes the plain form. Everything here is sent, so only what a provider documents belongs in it.
"""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True)
class ChatProfile:
    """Chat Completions. The defaults are what OpenAI wrote down and most others copied."""

    longest: str = "max_tokens"  # the name of the field for the longest answer
    level: tuple[str, ...] = ("reasoning_effort",)  # where the level of thinking goes
    off: dict = field(default_factory=lambda: {"reasoning_effort": "none"})
    asks_for_usage: bool = True  # False: it counts the tokens anyway, and does not know the field
    always: dict = field(default_factory=dict)
    with_tools: dict = field(default_factory=dict)
    with_thinking: dict = field(default_factory=dict)  # for models that are known to think
    chat_id: str = ""  # the field that keeps the requests of one chat near its cache
    names: dict[str, str] = field(default_factory=dict)  # settings that have another name there
    filler: Literal["", "calls", "answers"] = ""  # which old messages it refuses without `reasoning_content`
    short_ids: bool = False  # ids of calls are exactly nine letters or digits
    pictures_in_results: bool = False
    pdf: Literal["", "file", "document_url"] = ""  # how it takes a PDF. Empty: as text.
    answer_after_tools: bool = False  # refuses a message of the person right after the result of a tool
    marks_cache: bool = False  # Claude is there, and has to be told what to keep in its cache


@dataclass(frozen=True, slots=True)
class ResponsesProfile:
    """OpenAI's Responses. The defaults are for OpenAI itself and for Azure."""

    items_go_back: bool = True  # False: only words and calls do, and pictures from tools need their own message
    summaries: bool = True  # thinking is only shown to those who ask for a summary
    chat_id: bool = True  # knows `prompt_cache_key`
    system_as_message: bool = False
    files: bool = True
    # Without a place OpenAI searches as if everyone lived in the United States.
    search: dict = field(default_factory=lambda: {"type": "web_search", "user_location": {"type": "approximate"}})
    search_beside_tools: bool = True
    packed_vectors: bool = False  # embeddings only come as bytes in base64


_NOT_ENABLED = {"reasoning": {"enabled": False}}
_DISABLED = {"thinking": {"type": "disabled"}}

CHAT = {
    "openrouter": ChatProfile(
        level=("reasoning", "effort"),
        off=_NOT_ENABLED,
        with_tools={"provider": {"require_parameters": True}},  # else a host may get the request that ignores tools
        chat_id="session_id",
        pdf="file",
        marks_cache=True,
    ),
    "groq": ChatProfile(longest="max_completion_tokens", with_thinking={"reasoning_format": "parsed"}),
    "mistral": ChatProfile(
        asks_for_usage=False,
        chat_id="prompt_cache_key",
        names={"seed": "random_seed"},
        short_ids=True,
        pictures_in_results=True,
        pdf="document_url",
        answer_after_tools=True,
    ),
    "deepseek": ChatProfile(off=_DISABLED, filler="answers"),
    "together": ChatProfile(off=_NOT_ENABLED, asks_for_usage=False),
    "fireworks": ChatProfile(
        asks_for_usage=False,
        always={"context_length_exceeded_behavior": "error"},  # else it shortens the answer without a word
        chat_id="prompt_cache_key",
    ),
    "cerebras": ChatProfile(longest="max_completion_tokens", chat_id="prompt_cache_key"),
    "moonshot": ChatProfile(off=_DISABLED, filler="calls"),
    "zai": ChatProfile(off=_DISABLED),
}

RESPONSES = {
    "xai": ResponsesProfile(
        summaries=False,  # they come without being asked for
        system_as_message=True,
        search={"type": "web_search"},
        search_beside_tools=False,
    ),
    "perplexity": ResponsesProfile(
        items_go_back=False,
        summaries=False,
        chat_id=False,
        files=False,
        search={"type": "web_search"},
        packed_vectors=True,
    ),
}


def chat_profile(preset: str) -> ChatProfile:
    return CHAT.get(preset, ChatProfile())


def responses_profile(preset: str) -> ResponsesProfile:
    return RESPONSES.get(preset, ResponsesProfile())
