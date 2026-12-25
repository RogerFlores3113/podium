"""One adapter per wire protocol. They load on first use, so Podium starts without waiting for them."""

from functools import cache
from importlib import import_module

from app.providers.base import Adapter

MODULES = {
    "openai-chat": "app.providers.openai_chat",
    "openai-responses": "app.providers.openai_responses",
    "anthropic": "app.providers.anthropic",
    "gemini": "app.providers.gemini",
    "ollama": "app.providers.ollama",
}


@cache
def adapter_for(protocol: str) -> Adapter:
    """Every adapter module defines one class named `Adapter`."""
    return import_module(MODULES[protocol]).Adapter()
