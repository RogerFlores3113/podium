"""Providers and runtimes Podium knows by name, so that only the key is left to enter.

A new one is a new record here. Everything that differs between them on the wire belongs to the adapters,
which look at `id`.
"""

from dataclasses import dataclass
from typing import Literal

from app.providers.base import Protocols


@dataclass(frozen=True, slots=True)
class Preset:
    id: str
    name: str
    protocol: Protocols
    base_url: str = ""  # empty when only the person knows it
    address_example: str = ""
    version: str = "/v1"  # what people leave out at the end of an address
    local: bool = False  # runs on this computer or network
    key: Literal["needed", "optional"] = "needed"
    key_url: str = ""  # the page where a key is made
    key_prefixes: tuple[str, ...] = ()  # only those no other provider uses
    key_env: tuple[str, ...] = ()
    catalog: str = ""  # its folder on models.dev, where its models are described
    # Which of its models to begin with, as of 2026-12-24. Empty for places that serve models of many makers.
    first_model: str = ""
    image_model: str = ""  # for pictures. Empty: the newest one
    transcription_model: str = ""  # for dictation. Empty: the newest one


# The ones most people have come first.
_ALL = (
    Preset(
        "openai",
        "OpenAI",
        "openai-responses",
        "https://api.openai.com/v1",
        key_url="https://platform.openai.com/api-keys",
        key_prefixes=("sk-svcacct-", "sk-proj-"),
        key_env=("OPENAI_API_KEY",),
        catalog="openai",
        first_model="gpt-6.2-sol",
        image_model="gpt-image-2.6-flare",
        transcription_model="gpt-transcribe",
    ),
    Preset(
        "anthropic",
        "Anthropic",
        "anthropic",
        "https://api.anthropic.com",
        key_url="https://platform.claude.com/settings/keys",
        key_prefixes=("sk-ant-",),
        key_env=("ANTHROPIC_API_KEY",),
        catalog="anthropic",
        first_model="claude-opus-5-6",
    ),
    Preset(
        "google",
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com",
        key_url="https://aistudio.google.com/apikey",
        key_prefixes=("AIza", "AQ."),
        key_env=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        catalog="google",
        first_model="gemini-helium",
        image_model="gemini-nano-banana-3",
        transcription_model="gemini-3.5-transcribe",
    ),
    Preset(
        "openrouter",
        "OpenRouter",
        "openai-chat",
        "https://openrouter.ai/api/v1",
        key_url="https://openrouter.ai/keys",
        key_prefixes=("sk-or-",),
        key_env=("OPENROUTER_API_KEY",),
        catalog="openrouter",
        image_model="google/gemini-nano-banana-3",
        transcription_model="openai/gpt-transcribe",
    ),
    Preset("ollama", "Ollama", "ollama", "http://127.0.0.1:11434", local=True, key="optional"),
    Preset("lmstudio", "LM Studio", "openai-chat", "http://127.0.0.1:1234/v1", local=True, key="optional"),
    Preset(
        "xai",
        "xAI",
        "openai-responses",
        "https://api.x.ai/v1",
        key_url="https://console.x.ai",
        key_prefixes=("xai-",),
        key_env=("XAI_API_KEY",),
        catalog="xai",
        first_model="grok-4.7",
        image_model="grok-imagine-image-2.0",
        transcription_model="grok-voice-transcribe-2.0",
    ),
    Preset(
        "deepseek",
        "DeepSeek",
        "openai-chat",
        "https://api.deepseek.com",
        key_url="https://platform.deepseek.com/api_keys",
        key_env=("DEEPSEEK_API_KEY",),
        catalog="deepseek",
        first_model="deepseek-flash",
    ),
    Preset(
        "mistral",
        "Mistral",
        "openai-chat",
        "https://api.mistral.ai/v1",
        key_url="https://console.mistral.ai/api-keys",
        key_env=("MISTRAL_API_KEY",),
        catalog="mistral",
        first_model="mistral-large-latest",
        transcription_model="voxtral-mini-transcribe-3-1",
    ),
    Preset(
        "groq",
        "Groq",
        "openai-chat",
        "https://api.groq.com/openai/v1",
        key_url="https://console.groq.com/keys",
        key_prefixes=("gsk_",),
        key_env=("GROQ_API_KEY",),
        catalog="groq",
        transcription_model="whisper-large-v3-turbo",
    ),
    Preset(
        "perplexity",
        "Perplexity",
        "openai-responses",
        "https://api.perplexity.ai/v1",
        key_prefixes=("pplx-",),
        key_env=("PERPLEXITY_API_KEY",),
        catalog="perplexity-agent",
    ),
    Preset(
        "together",
        "Together AI",
        "openai-chat",
        "https://api.together.ai/v1",
        key_url="https://api.together.ai/settings/api-keys",
        key_prefixes=("tgp_v1_",),
        key_env=("TOGETHER_API_KEY",),
        catalog="togetherai",
    ),
    Preset(
        "fireworks",
        "Fireworks AI",
        "openai-chat",
        "https://api.fireworks.ai/inference/v1",
        key_url="https://fireworks.ai/account/api-keys",
        key_prefixes=("fw_",),
        key_env=("FIREWORKS_API_KEY",),
        catalog="fireworks-ai",
    ),
    Preset(
        "cerebras",
        "Cerebras",
        "openai-chat",
        "https://api.cerebras.ai/v1",
        key_url="https://cloud.cerebras.ai",
        key_prefixes=("csk-",),
        key_env=("CEREBRAS_API_KEY",),
        catalog="cerebras",
    ),
    Preset(
        "huggingface",
        "Hugging Face",
        "openai-chat",
        "https://router.huggingface.co/v1",
        key_url="https://huggingface.co/settings/tokens",
        key_prefixes=("hf_",),
        key_env=("HF_TOKEN",),
        catalog="huggingface",
    ),
    Preset(
        "cohere",
        "Cohere",
        "openai-chat",
        "https://api.cohere.ai/compatibility/v1",
        key_url="https://dashboard.cohere.com/api-keys",
        key_env=("COHERE_API_KEY",),
        catalog="cohere",
        first_model="command-a-plus-05-2026",
        transcription_model="cohere-transcribe-2.0",
    ),
    Preset(
        "moonshot",
        "Moonshot AI",
        "openai-chat",
        "https://api.moonshot.ai/v1",
        key_env=("MOONSHOT_API_KEY",),
        catalog="moonshotai",
        first_model="kimi-k3.1-pro",
    ),
    Preset(
        "zai",
        "Z.ai",
        "openai-chat",
        "https://api.z.ai/api/paas/v4",
        key_env=("ZAI_API_KEY", "ZHIPU_API_KEY"),
        catalog="zai",
        first_model="glm-5.4",
    ),
    Preset(
        "nvidia",
        "NVIDIA",
        "openai-chat",
        "https://integrate.api.nvidia.com/v1",
        key_prefixes=("nvapi-",),
        key_env=("NVIDIA_API_KEY",),
        catalog="nvidia",
    ),
    Preset(
        "deepinfra",
        "DeepInfra",
        "openai-chat",
        "https://api.deepinfra.com/v1/openai",
        key_env=("DEEPINFRA_API_KEY",),
        catalog="deepinfra",
    ),
    Preset(
        "azure",
        "Azure OpenAI",
        "openai-responses",
        address_example="https://your-resource.openai.azure.com/openai/v1",
        version="/openai/v1",
        key_env=("AZURE_OPENAI_API_KEY", "AZURE_API_KEY"),
        catalog="azure",
    ),
    Preset(
        "ollama-cloud",
        "Ollama Cloud",
        "ollama",
        "https://ollama.com",
        key_url="https://ollama.com/settings/keys",
        key_env=("OLLAMA_API_KEY",),
        catalog="ollama-cloud",
    ),
    Preset("llamacpp", "llama.cpp", "openai-chat", "http://127.0.0.1:8080/v1", local=True, key="optional"),
    Preset("vllm", "vLLM", "openai-chat", "http://127.0.0.1:8000/v1", local=True, key="optional"),
    Preset("litellm", "LiteLLM", "openai-chat", "http://127.0.0.1:4000/v1", local=True, key="optional"),
    Preset("custom", "Another address", "openai-chat", address_example="https://example.com/v1", key="optional"),
)

PRESETS = {preset.id: preset for preset in _ALL}


def preset_for_key(key: str) -> Preset | None:
    """Whose key this is. None when it could belong to several, like everything that only begins with sk-."""
    return next((preset for preset in PRESETS.values() if key.strip().startswith(preset.key_prefixes)), None)
