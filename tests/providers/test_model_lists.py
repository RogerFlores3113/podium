"""Model lists as the providers send them, and what Podium knows about each model afterwards."""

import httpx2
import pytest

from app.providers.base import ProviderError, Target
from app.providers.catalog import complete
from app.providers.model_lists import MOST_MODELS, kind_by_name, list_models
from app.providers.presets import PRESETS
from tests.providers.wire import KEY, Answer, reply

EFFORTS = ["low", "medium", "high"]


async def said(server, http, preset: str, base: str, answers: dict) -> list[dict]:
    """What the list says of each model. Fields it leaves open are missing, so that the catalog can fill them in."""
    for path, answer in answers.items():
        server.on(path, answer if isinstance(answer, Answer) else reply(answer))
    models = await list_models(http, server.target(base, preset=preset))
    return [model.model_dump(exclude_unset=True, exclude_none=True) for model in models]


async def failure(request) -> ProviderError:
    with pytest.raises(ProviderError) as caught:
        await request
    return caught.value


# ---- what each provider's list says ----

OPENAI = (
    "openai",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [
                {"id": "gpt-6.2-sol", "object": "model", "created": 1764547200, "owned_by": "openai"},
                {"id": "text-embedding-3-small", "object": "model", "created": 1705948997, "owned_by": "system"},
                {"id": "gpt-image-2", "object": "model", "created": 1705948997, "owned_by": "system"},
                {"id": "gpt-realtime-2", "object": "model", "created": 1705948997, "owned_by": "system"},
                {"id": "gpt-4o", "object": "model", "created": 1, "owned_by": "system", "shutdown_date": "2027-03-26"},
            ],
        }
    },
    [
        {"id": "gpt-6.2-sol"},
        {"id": "text-embedding-3-small", "kind": "embedding"},
        {"id": "gpt-image-2", "kind": "image"},
        {"id": "gpt-realtime-2", "kind": "other"},
        {"id": "gpt-4o", "ends": "2027-03-26"},
    ],
)

OPENROUTER = (
    "openrouter",
    "/api/v1",
    {
        "/api/v1/key": {"data": {"label": "sk-or-v1-abc...xyz", "usage": 1.5, "limit": None}},
        "/api/v1/models": {
            "data": [
                {
                    "id": "anthropic/claude-opus-5.6",
                    "name": "Anthropic: Claude Opus 5.6",
                    "created": 1766275200,
                    "context_length": 1000000,
                    "architecture": {
                        "modality": "text+image+file->text",
                        "input_modalities": ["text", "image", "file"],
                        "output_modalities": ["text"],
                    },
                    "pricing": {
                        "prompt": "0.000005",
                        "completion": "0.000025",
                        "input_cache_read": "0.0000005",
                        "input_cache_write": "0.00000625",
                    },
                    "top_provider": {"context_length": 1000000, "max_completion_tokens": 128000, "is_moderated": True},
                    "supported_parameters": ["max_tokens", "reasoning", "tools", "tool_choice"],
                    "expiration_date": None,
                    "reasoning": {
                        "mandatory": False,
                        "default_effort": "high",
                        "default_enabled": True,
                        "supported_efforts": ["max", "xhigh", "high", "medium", "low"],
                        "supports_max_tokens": True,
                    },
                },
                {
                    "id": "maker/always-thinks",
                    "name": "Maker: Always thinks",
                    "created": 1766275200,
                    "context_length": 131072,
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "pricing": {"prompt": "-1", "completion": "-1"},  # it varies
                    "top_provider": {"context_length": 131072, "max_completion_tokens": 117964},  # nine tenths: made up
                    "supported_parameters": ["max_tokens", "reasoning"],
                    "expiration_date": "2027-01-31",
                    "reasoning": {"mandatory": True, "supported_efforts": None},
                },
                {
                    "id": "maker/thinks-when-asked",
                    "name": "Maker: Thinks when asked",
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "supported_parameters": ["reasoning"],
                    "reasoning": {"mandatory": False, "default_effort": "high", "default_enabled": False},
                },
                {"id": "openai/gpt-6.2-sol:batch", "name": "Only for batches", "context_length": 1050000},
                {
                    "id": "openai/text-embedding-3-small",
                    "name": "OpenAI: Text Embedding 3 Small",
                    "context_length": 8192,
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["embeddings"]},
                    "pricing": {"prompt": "0.00000002", "completion": "0"},
                    "top_provider": {"context_length": 8192, "max_completion_tokens": None},
                    "supported_parameters": [],
                },
            ]
        },
    },
    [
        {
            "id": "anthropic/claude-opus-5.6",
            "name": "Anthropic: Claude Opus 5.6",
            "kind": "chat",
            "context": 1000000,
            "max_output": 128000,
            "images": True,
            "pdfs": True,
            "tools": True,
            "reasoning": {"efforts": [*EFFORTS, "xhigh", "max"], "default": "high", "can_turn_off": True},
            "price": {"input": 5, "output": 25, "cached": 0.5, "cache_write": 6.25},
            "released": "2025-12-21",
        },
        {
            "id": "maker/always-thinks",
            "name": "Maker: Always thinks",
            "kind": "chat",
            "context": 131072,
            "images": False,
            "pdfs": False,
            "tools": False,
            "reasoning": {"efforts": EFFORTS, "can_turn_off": False},
            "released": "2025-12-21",
            "ends": "2027-01-31",
        },
        {
            "id": "maker/thinks-when-asked",
            "name": "Maker: Thinks when asked",
            "kind": "chat",
            "images": False,
            "pdfs": False,
            "tools": False,
            "reasoning": {"efforts": EFFORTS, "default": "none", "can_turn_off": True},
        },
        {
            "id": "openai/text-embedding-3-small",
            "name": "OpenAI: Text Embedding 3 Small",
            "kind": "embedding",
            "context": 8192,
            "images": False,
            "pdfs": False,
            "tools": False,
            "price": {"input": 0.02, "output": 0},
        },
    ],
)

GROQ = (
    "groq",
    "/openai/v1",
    {
        "/openai/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "qwen/qwen3.8-27b",
                    "object": "model",
                    "created": 1,
                    "active": True,
                    "context_window": 131072,
                    "max_completion_tokens": 16384,
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                    "supported_features": ["tools", "json_mode", "reasoning"],
                    "pricing": {"prompt": "0.0000008", "completion": "0.000004", "input_cache_read": "0.0000004"},
                },
                {"id": "old/retired", "active": False, "context_window": 8192},
                {
                    "id": "whisper-large-v3",
                    "active": True,
                    "context_window": 448,
                    "input_modalities": ["audio"],
                    "output_modalities": ["transcription"],
                },
            ],
        }
    },
    [
        {
            "id": "qwen/qwen3.8-27b",
            "kind": "chat",
            "context": 131072,
            "max_output": 16384,
            "images": True,
            "tools": True,
            "reasoning": {},
            "price": {"input": 0.8, "output": 4, "cached": 0.4},
        },
        {"id": "whisper-large-v3", "kind": "transcription", "context": 448, "images": False},
    ],
)

MISTRAL_ABILITIES = {"completion_chat": True, "function_calling": True, "reasoning": True, "vision": True}
MISTRAL = (
    "mistral",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "mistral-small-latest",
                    "name": "mistral-small-2603",
                    "capabilities": MISTRAL_ABILITIES,
                    "max_context_length": 262144,
                    "reasoning_efforts": ["none", "high"],
                    "aliases": ["mistral-small-2603"],
                    "deprecation": None,
                    "released_at": "2026-03-16",
                },
                {
                    "id": "magistral-old",
                    "name": "magistral-old",
                    "capabilities": MISTRAL_ABILITIES | {"function_calling": False, "vision": False},
                    "max_context_length": 40960,
                    "reasoning_efforts": [],  # it thinks, and takes no effort
                    "deprecation": "2027-02-28T12:00:00Z",
                },
                {
                    "id": "mistral-embed",
                    "capabilities": {"completion_chat": False, "function_calling": False, "embedding": True},
                    "max_context_length": 8192,
                },
                {"id": "mistral-ocr-latest", "capabilities": {"completion_chat": False, "ocr": True}},
            ],
        }
    },
    [
        {
            "id": "mistral-small-latest",
            "kind": "chat",
            "context": 262144,
            "images": True,
            "tools": True,
            "reasoning": {"efforts": ["high"], "can_turn_off": True},
            "released": "2026-03-16",
        },
        {
            "id": "magistral-old",
            "kind": "chat",
            "context": 40960,
            "images": False,
            "tools": False,
            "reasoning": {"efforts": [], "can_turn_off": False},
            "ends": "2027-02-28",
        },
        {"id": "mistral-embed", "kind": "embedding", "context": 8192, "tools": False},
        {"id": "mistral-ocr-latest", "kind": "other"},
    ],
)

DEEPSEEK = (
    "deepseek",
    "",
    {
        "/models": {
            "object": "list",
            "data": [
                {
                    "id": "deepseek-flash",
                    "object": "model",
                    "owned_by": "deepseek",
                    "context_window": 1048576,
                    "max_output_tokens": 393216,
                    "effort": {"supported_levels": ["low", "high", "max"]},
                }
            ],
        }
    },
    [
        {
            "id": "deepseek-flash",
            "context": 1048576,
            "max_output": 393216,
            "reasoning": {"efforts": ["low", "high", "max"], "can_turn_off": True},
        }
    ],
)

XAI = (
    "xai",
    "/v1",
    {
        "/v1/language-models": {
            "models": [
                {
                    "id": "grok-4.5",
                    "created": 1743724800,
                    "aliases": ["grok-4.5-latest"],
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                    "prompt_text_token_price": 20000,
                    "cached_prompt_text_token_price": 5000,
                    "completion_text_token_price": 60000,
                    "max_prompt_length": 500000,
                }
            ]
        },
        "/v1/image-generation-models": {
            "models": [
                {
                    "id": "grok-imagine-image-2.0",
                    "created": 1789500000,
                    "aliases": ["grok-imagine-image-latest"],
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["image"],
                }
            ]
        },
    },
    [
        {
            "id": "grok-4.5",
            "kind": "chat",
            "context": 500000,
            "images": True,
            "pdfs": False,
            "price": {"input": 2, "output": 6, "cached": 0.5},
        },
        {"id": "grok-imagine-image-2.0", "kind": "image", "images": True},
        {"id": "grok-voice-transcribe-2.0", "kind": "transcription"},
    ],
)

TOGETHER = (
    "together",
    "/v1",
    {
        "/v1/models": [
            {
                "id": "deepseek-ai/DeepSeek-V4.1-Flash-1214",
                "object": "model",
                "created": 0,
                "type": "chat",
                "display_name": "DeepSeek V4.1 Flash",
                "context_length": 1048576,
                "pricing": {"hourly": 0, "input": 0.17, "output": 0.25, "cached_input": 0.02},
            },
            {"id": "x/img", "object": "model", "created": 0, "type": "image"},
            {"id": "x/finishes-sentences", "object": "model", "created": 0, "type": "language"},
        ]
    },
    [
        {
            "id": "deepseek-ai/DeepSeek-V4.1-Flash-1214",
            "name": "DeepSeek V4.1 Flash",
            "kind": "chat",
            "context": 1048576,
            "price": {"input": 0.17, "output": 0.25, "cached": 0.02},
        },
        {"id": "x/img", "kind": "image"},
        {"id": "x/finishes-sentences", "kind": "other"},
    ],
)

FIREWORKS_PRICES = [
    {"sku": "LLM input tokens (cached)", "amount": "0.14", "unit": "1M tokens"},
    {"sku": "LLM input tokens (uncached)", "amount": "1.4", "unit": "1M tokens"},
    {"sku": "LLM output tokens", "amount": "4.4", "unit": "1M tokens"},
]
FIREWORKS = (
    "fireworks",
    "/inference/v1",
    {
        "/v1/serverless/models": {
            "object": "list",
            "data": [
                {
                    "id": "accounts/fireworks/models/glm-5p2",
                    "object": "model",
                    "service_tier": "priority",
                    "usage_identifier": "glm-5p2#priority",
                    "pricing": [{"sku": "LLM output tokens", "amount": "99", "unit": "1M tokens"}],
                    "context_length": 1,
                },
                {
                    "id": "accounts/fireworks/models/glm-5p2",
                    "object": "model",
                    "serverless_mode": "standard",
                    "pricing": FIREWORKS_PRICES,
                    "display_name": "GLM 5.2",
                    "context_length": 202752,
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                    "created": 1771372800,
                },
                {
                    "id": "accounts/fireworks/models/qwen4-embedding-8b",
                    "display_name": "Qwen4 Embedding 8B",
                    "input_modalities": ["text"],
                    "output_modalities": ["embeddings"],
                },
            ],
        }
    },
    [
        {
            "id": "accounts/fireworks/models/glm-5p2",
            "name": "GLM 5.2",
            "kind": "chat",
            "context": 202752,
            "images": True,
            "price": {"input": 1.4, "output": 4.4, "cached": 0.14},
        },
        {
            "id": "accounts/fireworks/models/qwen4-embedding-8b",
            "name": "Qwen4 Embedding 8B",
            "kind": "embedding",
            "images": False,
        },
    ],
)

CEREBRAS = (
    "cerebras",
    "/v1",
    {
        "/v1/models": {"object": "list", "data": [{"id": "qwen-3.8-27b", "object": "model"}]},
        "/public/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "qwen-3.8-27b",
                    "name": "Qwen 3.8 27B",
                    "created": 1,
                    "architecture": {"modality": "text+vision"},
                    "capabilities": {"function_calling": True, "tools": True, "reasoning": True, "vision": True},
                    "limits": {"max_completion_tokens": 32768, "max_context_length": 65536},  # of the free plan
                    "pricing": {"prompt": "0.00000099", "completion": "0.00000149"},
                    "deprecated": False,
                    "preview": False,
                },
                {
                    "id": "new-one",
                    "name": "New One",
                    "capabilities": {"tools": False, "reasoning": False, "vision": False},
                    "pricing": {"prompt": "0", "completion": "0"},  # not decided yet
                    "preview": True,
                },
                {"id": "old-one", "name": "Old One", "deprecated": True},
            ],
        },
    },
    [
        {
            "id": "qwen-3.8-27b",
            "name": "Qwen 3.8 27B",
            "images": True,
            "tools": True,
            "reasoning": {},
            "price": {"input": 0.99, "output": 1.49},
        },
        {"id": "new-one", "name": "New One", "images": False, "tools": False},
    ],
)

HUGGINGFACE = (
    "huggingface",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "zai-org/GLM-5.2",
                    "object": "model",
                    "created": 1,
                    "owned_by": "zai-org",
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
                    "providers": [
                        {
                            "provider": "novita",
                            "status": "live",
                            "context_length": 131072,
                            "pricing": {"input": 0.6, "output": 2.2, "input_cache_read": 0.11},
                            "supports_tools": False,
                        },
                        {
                            "provider": "together",
                            "status": "live",
                            "context_length": 202752,
                            "pricing": {"input": 1.4, "output": 4.4},
                            "supports_tools": True,
                        },
                        {"provider": "gone", "status": "error", "context_length": 999999, "supports_tools": True},
                    ],
                },
                {"id": "nobody/hosts-this", "providers": [{"provider": "x", "status": "staging"}]},
                {"id": "nothing/known", "providers": [{"provider": "x", "status": "live"}]},
            ],
        }
    },
    [
        {
            "id": "zai-org/GLM-5.2",
            "kind": "chat",
            "context": 202752,
            "images": False,
            "tools": True,
            "price": {"input": 0.6, "output": 2.2, "cached": 0.11},
        },
        {"id": "nothing/known"},
    ],
)

MOONSHOT = (
    "moonshot",
    "/v1",
    {"/v1/models": {"object": "list", "data": [{"id": "kimi-k3", "object": "model", "context_length": 262144}]}},
    [{"id": "kimi-k3", "context": 262144}],
)

NVIDIA = (
    "nvidia",
    "/v1",
    {
        "/v1/chat/completions": reply({"detail": "messages: Field required"}, 422),
        "/v1/models": {
            "object": "list",
            "data": [
                {"id": "nvidia/nemotron-3-ultra-550b-a55b", "object": "model"},
                {"id": "nvidia/nemotron-3.5-rerank-8b", "object": "model"},
                {"id": "nvidia/nemotron-3.5-decision-8b", "object": "model"},
                {"id": "nvidia/magpie-tts-zeroshot", "object": "model"},
            ],
        },
    },
    [
        {"id": "nvidia/nemotron-3-ultra-550b-a55b"},
        {"id": "nvidia/nemotron-3.5-rerank-8b", "kind": "other"},
        {"id": "nvidia/nemotron-3.5-decision-8b", "kind": "other"},
        {"id": "nvidia/magpie-tts-zeroshot", "kind": "other"},
    ],
)

DEEPINFRA_PRICE = {
    "type": "tokens",
    "cents_per_input_token": 0.000075,
    "cents_per_output_token": 0.00024,
    "rate_per_input_token_cached": 0.18666667,
    "discount": 0.25,
}
DEEPINFRA = (
    "deepinfra",
    "/v1/openai",
    {
        "/v1/openai/chat/completions": reply({"detail": "model is required"}, 422),
        "/models/list": [
            {
                "model_name": "zai-org/GLM-5.2",
                "type": "text-generation",
                "tags": ["tools", "reasoning", "can-disable-reasoning"],
                "pricing": DEEPINFRA_PRICE | {"discount_ends_at": None},
                "max_tokens": 202752,
                "deprecated": None,
            },
            {
                "model_name": "cheap/for-a-while",
                "type": "text-generation",
                "tags": ["non-reasoning", "multimodal"],
                "pricing": DEEPINFRA_PRICE | {"discount_ends_at": 4102444800},
                "max_tokens": 8192,
                "deprecated": 4102444800,
            },
            {"model_name": "gone/already", "type": "text-generation", "deprecated": 1735689600, "replaced_by": "x"},
            {
                "model_name": "google/embeddinggemma-300m",
                "type": "embeddings",
                "pricing": {"type": "input_tokens", "cents_per_input_token": 2e-7},
                "max_tokens": 2048,
            },
        ],
    },
    [
        {
            "id": "zai-org/GLM-5.2",
            "kind": "chat",
            "context": 202752,
            "images": False,
            "tools": True,
            "reasoning": {},
            "price": {"input": 0.5625, "output": 1.8, "cached": 0.105},
        },
        {
            "id": "cheap/for-a-while",
            "kind": "chat",
            "context": 8192,
            "images": True,
            "tools": False,
            "price": {"input": 0.75, "output": 2.4, "cached": 0.14},
            "ends": "2100-01-01",
        },
        {"id": "google/embeddinggemma-300m", "kind": "embedding", "context": 2048},
    ],
)

COHERE = (
    "cohere",
    "/compatibility/v1",
    {
        "/v1/models": {
            "models": [
                {"name": "command-a-03-2025", "endpoints": ["generate", "chat"], "context_length": 288000},
                {"name": "embed-v4.0", "endpoints": ["embed"], "context_length": 128000},
                {"name": "rerank-v4", "endpoints": ["rerank"]},
                {"name": "cohere-transcribe-2.0", "endpoints": ["transcriptions"]},
            ]
        }
    },
    [
        {"id": "command-a-03-2025", "kind": "chat", "context": 288000},
        {"id": "embed-v4.0", "kind": "embedding", "context": 128000},
        {"id": "rerank-v4", "kind": "other"},
        {"id": "cohere-transcribe-2.0", "kind": "transcription"},
    ],
)

PERPLEXITY = (
    "perplexity",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "perplexity/sonar",
                    "object": "model",
                    "owned_by": "perplexity",
                    "pricing": {
                        "input": 0.25,
                        "output": 2.5,
                        "cache_read": 0.0625,
                        "cache_write": None,
                        "unit": "usd_per_1m_tokens",
                    },
                },
                {"id": "openai/gpt-6-luna", "object": "model", "owned_by": "openai", "pricing": None},
            ],
        }
    },
    [
        {"id": "perplexity/sonar", "price": {"input": 0.25, "output": 2.5, "cached": 0.0625}},
        {"id": "openai/gpt-6-luna"},
    ],
)

LM_STUDIO = (
    "lmstudio",
    "/v1",
    {
        "/v1/models": {"object": "list", "data": [{"id": "google/gemma-4-26b-a4b", "object": "model"}]},
        "/api/v1/models": {
            "models": [
                {
                    "type": "llm",
                    "publisher": "google",
                    "key": "google/gemma-4-26b-a4b",
                    "display_name": "Gemma 4 26B A4B",
                    "size_bytes": 17990911801,
                    "loaded_instances": [{"id": "google/gemma-4-26b-a4b", "config": {"context_length": 4096}}],
                    "max_context_length": 262144,
                    "capabilities": {
                        "vision": True,
                        "trained_for_tool_use": True,
                        "reasoning": {"allowed_options": ["off", "on"], "default": "on"},
                    },
                },
                {
                    "type": "llm",
                    "key": "openai/gpt-oss-20b",
                    "display_name": "GPT-OSS 20B",
                    "size_bytes": 12109566560,
                    "loaded_instances": [],
                    "max_context_length": 131072,
                    "capabilities": {
                        "vision": False,
                        "trained_for_tool_use": True,
                        "reasoning": {"allowed_options": EFFORTS, "default": "low"},
                    },
                },
                {
                    "type": "embedding",
                    "key": "text-embedding-nomic-embed-text-v1.5",
                    "display_name": "Nomic Embed Text v1.5",
                    "size_bytes": 84106624,
                    "loaded_instances": [],
                    "max_context_length": 2048,
                },
                {"type": "decision", "key": "decides", "max_context_length": None, "loaded_instances": []},
            ]
        },
    },
    [
        {
            "id": "google/gemma-4-26b-a4b",
            "name": "Gemma 4 26B A4B",
            "kind": "chat",
            "context": 4096,
            "images": True,
            "tools": True,
            "reasoning": {"efforts": [], "can_turn_off": True},
            "loaded": True,
            "size": 17990911801,
        },
        {
            "id": "openai/gpt-oss-20b",
            "name": "GPT-OSS 20B",
            "kind": "chat",
            "context": 131072,
            "images": False,
            "tools": True,
            "reasoning": {"efforts": EFFORTS, "default": "low", "can_turn_off": False},
            "loaded": False,
            "size": 12109566560,
        },
        {
            "id": "text-embedding-nomic-embed-text-v1.5",
            "name": "Nomic Embed Text v1.5",
            "kind": "embedding",
            "context": 2048,
            "loaded": False,
            "size": 84106624,
        },
        {"id": "decides", "kind": "other", "loaded": False},
    ],
)

OLDER_LM_STUDIO = (
    "lmstudio",
    "/v1",
    {
        "/v1/models": {"object": "list", "data": [{"id": "qwen2-vl-7b-instruct", "object": "model"}]},
        "/api/v1/models": reply({"error": "Unexpected endpoint or method."}, 404),
        "/api/v0/models": {
            "object": "list",
            "data": [
                {"id": "qwen2-vl-7b-instruct", "type": "vlm", "state": "loaded", "max_context_length": 32768},
                {"id": "llama-3.1-8b", "type": "llm", "state": "not-loaded", "max_context_length": 131072},
                {"id": "nomic", "type": "embeddings", "state": "not-loaded", "max_context_length": 2048},
            ],
        },
    },
    [
        {"id": "qwen2-vl-7b-instruct", "kind": "chat", "context": 32768, "images": True, "loaded": True},
        {"id": "llama-3.1-8b", "kind": "chat", "context": 131072, "images": False, "loaded": False},
        {"id": "nomic", "kind": "embedding", "context": 2048, "images": False, "loaded": False},
    ],
)

OLD_LM_STUDIO = (  # L10
    "lmstudio",
    "/v1",
    {
        "/api/v1/models": reply({"error": "Unexpected endpoint or method."}, 404),
        "/api/v0/models": reply({"error": "Unexpected endpoint or method."}, 404),
        "/v1/models": {"object": "list", "data": [{"id": "gemma", "object": "model"}]},
    },
    [{"id": "gemma"}],
)

LLAMA_CPP = (
    "llamacpp",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "/models/gpt-oss-20b-Q4_K_M.gguf",
                    "object": "model",
                    "created": 1766570400,
                    "owned_by": "llamacpp",
                    "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                    "meta": {"n_ctx": 16384, "n_ctx_train": 131072, "size": 12109566560},
                }
            ],
        },
        "/props": {
            "chat_template_caps": {"reasoning_effort_levels": EFFORTS, "reasoning_effort_rejected": []},
            "modalities": {"vision": True},
        },
    },
    [
        {
            "id": "/models/gpt-oss-20b-Q4_K_M.gguf",
            "name": "gpt-oss-20b-Q4_K_M",
            "context": 16384,
            "images": True,
            "reasoning": {"efforts": EFFORTS, "can_turn_off": False},
            "loaded": True,
            "size": 12109566560,
        }
    ],
)

LLAMA_CPP_ROUTER = (
    "llamacpp",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [
                {
                    "id": "ggml-org/gemma-3-4b-it-GGUF:Q4_K_M",
                    "status": {"value": "unloaded"},
                    "context_length": 32768,
                    "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
                },
                {
                    "id": "ggml-org/embeddinggemma-300m-GGUF",
                    "status": {"value": "loaded"},
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},  # always says text
                },
                {
                    "id": "my-decision-model",
                    "status": {"value": "unloaded"},
                    "architecture": {"input_modalities": ["text"], "output_modalities": ["decisions"]},
                },
            ],
        }
    },
    [
        {
            "id": "ggml-org/gemma-3-4b-it-GGUF:Q4_K_M",
            "name": "gemma-3-4b-it-GGUF:Q4_K_M",
            "context": 32768,
            "images": True,
            "loaded": False,
        },
        {
            "id": "ggml-org/embeddinggemma-300m-GGUF",
            "name": "embeddinggemma-300m-GGUF",
            "kind": "embedding",
            "images": False,
            "loaded": True,
        },
        {"id": "my-decision-model", "kind": "other", "images": False, "loaded": False},
    ],
)

LLAMA_CPP_STILL_LOADING = (  # L11
    "llamacpp",
    "/v1",
    {
        "/v1/models": {"object": "list", "data": [{"id": "m.gguf", "object": "model", "meta": None}]},
        "/props": reply({"error": {"code": 503, "message": "Loading model", "type": "unavailable_error"}}, 503),
    },
    [{"id": "m.gguf", "name": "m", "loaded": False}],
)

VLLM = (
    "vllm",
    "/v1",
    {
        "/v1/models": {
            "object": "list",
            "data": [{"id": "Qwen/Qwen3.8-27B", "object": "model", "owned_by": "vllm", "max_model_len": 40960}],
        }
    },
    [{"id": "Qwen/Qwen3.8-27B", "context": 40960}],
)

LITELLM = (
    "litellm",
    "/v1",
    {
        "/model_group/info": {
            "data": [
                {
                    "model_group": "claude",
                    "providers": ["anthropic"],
                    "max_input_tokens": 1000000,
                    "max_output_tokens": 128000,
                    "input_cost_per_token": 0.000005,
                    "output_cost_per_token": 0.000025,
                    "mode": "chat",
                    "supports_vision": True,
                    "supports_function_calling": True,
                    "supports_reasoning": True,
                    "supported_reasoning_efforts": ["low", "high"],
                },
                {
                    "model_group": "unknown-to-litellm",
                    "providers": ["openai"],
                    "max_input_tokens": None,
                    "mode": None,
                    "supports_vision": False,  # says it also when nobody knows
                    "supports_function_calling": False,
                    "supports_reasoning": False,
                },
                {"model_group": "draws", "mode": "image_generation"},
                {"model_group": "ranks", "mode": "rerank"},
            ]
        }
    },
    [
        {
            "id": "claude",
            "kind": "chat",
            "context": 1000000,
            "max_output": 128000,
            "images": True,
            "tools": True,
            "reasoning": {"efforts": ["low", "high"], "can_turn_off": False},
            "price": {"input": 5, "output": 25},
        },
        {"id": "unknown-to-litellm"},
        {"id": "draws", "kind": "image"},
        {"id": "ranks", "kind": "other"},
    ],
)

LITELLM_FOR_A_LIMITED_KEY = (
    "litellm",
    "/v1",
    {
        "/model_group/info": reply({"error": {"message": "Virtual key is not allowed to call this route."}}, 403),
        "/v1/models": {"data": [{"id": "claude", "object": "model", "mode": "chat", "max_input_tokens": 1000000}]},
    },
    [{"id": "claude", "kind": "chat", "context": 1000000}],
)

CUSTOM = (  # L06
    "custom",
    "/v1",
    {"/v1/models": {"object": "list", "data": [{"id": "m", "context_length": None}, {"id": "n"}]}},
    [{"id": "m"}, {"id": "n"}],
)

LISTS = [name for name, value in list(globals().items()) if isinstance(value, tuple) and len(value) == 4]


@pytest.mark.parametrize("name", LISTS)
async def test_a_list_tells_what_it_really_says_and_nothing_more(server, http, name):
    preset, base, answers, expected = globals()[name]
    assert await said(server, http, preset, base, answers) == expected


async def test_what_a_list_leaves_open_is_filled_in_by_the_catalog(server, http):
    server.on("/v1/models", reply(OPENAI[2]["/v1/models"]))
    models = await list_models(http, server.target(preset="openai"))
    chat, embedding, *_ = complete("openai", models)
    assert (chat.kind, chat.name, chat.context, chat.pdfs) == ("chat", "GPT-6.2 Sol", 1050000, True)
    assert embedding.kind == "embedding"


async def test_a_model_that_thinks_gets_its_levels_from_the_catalog(server, http):
    row = {"id": "openai/gpt-oss-120b", "active": True, "supported_features": ["reasoning"]}
    server.on("/openai/v1/models", reply({"data": [row]}))
    [model] = complete("groq", await list_models(http, server.target("/openai/v1", preset="groq")))
    assert model.reasoning.efforts == EFFORTS


# ---- lists with something wrong in them ----


@pytest.mark.parametrize(
    "rows",
    [
        [{"id": "ok"}, {"name": "no id"}, None],  # L12
        [{"id": "ok"}, {"id": "ok"}, "text", 7, {"id": None}, {"id": 5}],
        [{"id": "ok", "pricing": "free", "architecture": None, "context_length": 0}],
        [{"id": "ok", "pricing": {"prompt": "soon", "completion": None}, "input_modalities": None}],
        [{"id": "ok", "name": None, "context_length": "a lot"}],
        [{"id": "ok", "context_length": float("inf"), "pricing": {"prompt": "inf", "completion": "1"}}],
        [{"id": "ok", "context_length": float("nan"), "shutdown_date": 1e300}],
        [{"id": "ok", "shutdown_date": 1_766_275_200_000}],  # thousandths of a second
    ],
)
async def test_one_odd_entry_does_not_hide_the_others(server, http, rows):
    assert await said(server, http, "custom", "/v1", {"/v1/models": {"data": rows}}) == [{"id": "ok"}]


async def test_a_custom_server_is_understood_when_it_uses_words_many_others_use(server, http):
    row = {
        "id": "hub/model",
        "name": "A model",
        "context_window": 32000,
        "max_output_tokens": 4000,
        "input_modalities": ["text", "image"],
        "supported_parameters": ["tools"],
        "pricing": {"prompt": "0.000001", "completion": "0.000002"},
    }
    assert await said(server, http, "custom", "/v1", {"/v1/models": {"data": [row]}}) == [
        {
            "id": "hub/model",
            "name": "A model",
            "context": 32000,
            "max_output": 4000,
            "images": True,
            "tools": True,
            "price": {"input": 1, "output": 2},
        }
    ]


@pytest.mark.parametrize("payload", [{"data": []}, {"data": None}, []])
async def test_a_server_without_models_is_no_error(server, http, payload):
    assert await said(server, http, "custom", "/v1", {"/v1/models": payload}) == []


@pytest.mark.parametrize("payload", [{"hello": "world"}, "hello", 7, {"data": "none"}])
async def test_an_address_that_answers_something_else_is_not_a_model_server(server, http, payload):
    error = await failure(said(server, http, "custom", "/v1", {"/v1/models": payload}))
    assert error.kind == "bad_response"
    assert error.message == "The address of Testhost does not look like a model server. Check it in Settings."


async def test_a_list_in_which_nothing_makes_sense_is_no_empty_list(server, http):
    error = await failure(said(server, http, "custom", "/v1", {"/v1/models": {"data": [{"model": "a"}, "b"]}}))
    assert error.kind == "bad_response"


async def test_a_list_of_nothing_but_models_that_cannot_be_asked_is_an_empty_one(server, http):
    assert await said(server, http, "groq", "/v1", {"/v1/models": {"data": [{"id": "old", "active": False}]}}) == []


async def test_only_the_beginning_of_an_endless_list_is_read(server, http):
    server.on("/v1/models", reply({"data": [{"id": str(number)} for number in range(MOST_MODELS + 5)]}))
    assert len(await list_models(http, server.target())) == MOST_MODELS


# ---- servers without a list ----


@pytest.mark.parametrize("status", [404, 405])
async def test_a_server_without_a_list_has_no_models_and_that_is_no_error(server, http, status):  # L07
    missing = Answer([b"Not Found"], status, {"Content-Type": "text/plain"})
    assert await said(server, http, "custom", "/v1", {"/v1/models": missing, "/v1/v1/models": missing}) == []


async def test_an_address_without_its_version_is_not_taken_for_a_server_without_a_list(server, http):
    answers = {"/models": reply({"detail": "Not Found"}, 404), "/v1/models": {"data": [{"id": "m"}]}}
    error = await failure(said(server, http, "vllm", "", answers))
    assert (error.kind, error.status) == ("unknown_model", 404)
    assert error.message == f"Testhost has its models at {server.url}/v1. Correct the address in Settings."


async def test_azure_proves_the_key_and_lists_nothing(server, http):
    """It lists models of which none can be called: a request names a deployment, and that has a name of its own."""
    answers = {"/openai/v1/models": {"data": [{"id": "gpt-6.2-sol-2026-11-17"}]}}
    assert await said(server, http, "azure", "/openai/v1", answers) == []


async def test_a_wrong_address_of_azure_is_no_empty_list(server, http):
    answers = {"/models": reply({"error": {"code": "404", "message": "Resource not found"}}, 404)}
    assert (await failure(said(server, http, "azure", "", answers))).kind == "unknown_model"


async def test_a_wrong_address_of_lm_studio_is_noticed_although_the_better_list_is_there(server, http, no_waiting):
    """It answers status 200 to addresses it does not know."""
    answers = {
        "/models": {"error": "Unexpected endpoint or method. (GET /models)"},
        "/api/v1/models": {"models": [{"key": "gemma", "type": "llm"}]},
    }
    assert (await failure(said(server, http, "lmstudio", "", answers))).kind == "overloaded"


# ---- keys ----

NO = reply({"error": {"message": "User not found.", "code": 401}}, 401)


@pytest.mark.parametrize(
    ("preset", "base", "answers"),
    [
        ("openai", "/v1", {"/v1/models": NO}),
        ("openrouter", "/api/v1", {"/api/v1/key": NO, "/api/v1/models": OPENROUTER[2]["/api/v1/models"]}),  # L03
        ("cerebras", "/v1", {"/v1/models": NO, "/public/v1/models": CEREBRAS[2]["/public/v1/models"]}),
        ("nvidia", "/v1", NVIDIA[2] | {"/v1/chat/completions": NO}),
        ("deepinfra", "/v1/openai", DEEPINFRA[2] | {"/v1/openai/chat/completions": NO}),
        ("cohere", "/compatibility/v1", {"/v1/models": NO, "/compatibility/v1/models": {"data": []}}),
        ("azure", "/openai/v1", {"/openai/v1/models": NO}),
    ],
)
async def test_a_wrong_key_is_an_error_also_where_the_list_is_open_to_everyone(server, http, preset, base, answers):
    error = await failure(said(server, http, preset, base, answers))
    assert (error.kind, error.message) == ("bad_key", "Testhost did not accept the key. Check it in Settings.")


async def test_the_key_goes_along_and_also_the_persons_headers(server, http):
    server.on("/v1/models", reply({"data": []}))
    await list_models(http, server.target(headers={"X-Team": "7"}))
    assert server.request.headers["authorization"] == f"Bearer {KEY}"
    assert server.request.headers["x-team"] == "7"


async def ask_everyone(preset: str, base_url: str) -> list[httpx2.Request]:
    """The requests that go out, to whatever server. Every answer is an empty list."""
    sent = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(200, json={"data": [], "models": []})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as client:
        await list_models(client, Target("c", "Test", preset, "openai-chat", base_url, KEY))
    return sent


@pytest.mark.parametrize("preset", [preset.id for preset in PRESETS.values() if preset.protocol.startswith("openai")])
async def test_a_key_never_leaves_the_provider_it_belongs_to(preset):
    base_url = PRESETS[preset].base_url or "https://mine.example.com/v1"
    hosts = {request.url.host for request in await ask_everyone(preset, base_url)}
    assert hosts - {"huggingface.co"} == {httpx2.URL(base_url).host}
    assert ("huggingface.co" in hosts) == (preset == "huggingface")


async def test_a_wrong_key_for_hugging_face_is_found_out_at_its_main_address():
    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.url == "https://huggingface.co/api/whoami-v2":
            return httpx2.Response(401, json={"error": "Invalid username or password."})
        return httpx2.Response(200, json=HUGGINGFACE[2]["/v1/models"])

    target = Target("c", "Hugging Face", "huggingface", "openai-chat", "https://router.huggingface.co/v1", KEY)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as client:
        assert (await failure(list_models(client, target))).kind == "bad_key"


async def test_a_key_for_another_server_is_not_shown_to_hugging_face():
    sent = await ask_everyone("huggingface", "https://gateway.example.com/v1")
    assert [str(request.url) for request in sent] == ["https://gateway.example.com/v1/models"]


# ---- several addresses ----


async def test_when_the_better_list_is_down_the_simple_one_counts(server, http, no_waiting):
    answers = {
        "/v1/serverless/models": reply({"error": "down"}, 500),
        "/inference/v1/models": {"data": [{"id": "accounts/fireworks/models/glm-5p2"}]},
    }
    models = await said(server, http, "fireworks", "/inference/v1", answers)
    assert models == [{"id": "accounts/fireworks/models/glm-5p2"}]


async def test_a_server_that_is_off_is_asked_only_once():
    asked = []

    def off(request: httpx2.Request) -> httpx2.Response:
        asked.append(request.url.path)
        raise httpx2.ConnectError("refused", request=request)

    target = Target("c", "LiteLLM", "litellm", "openai-chat", "http://127.0.0.1:4000/v1")
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(off)) as client:
        assert (await failure(list_models(client, target))).kind == "not_running"
    assert asked == ["/model_group/info"]


async def test_openrouter_is_asked_for_every_kind_that_podium_can_use(server, http):
    server.on("/api/v1/key", reply({"data": {}}))
    server.on("/api/v1/models", reply({"data": []}))
    await list_models(http, server.target("/api/v1", preset="openrouter"))
    assert server.received[1].path == "/api/v1/models?output_modalities=text,embeddings,image,transcription"


@pytest.mark.parametrize(
    ("model_id", "kind"),
    [
        ("google/gemini-nano-banana-3", "image"),
        ("openai/gpt-5.4-image-2", "image"),
        ("openrouter/auto", "chat"),
        ("somebody/new-model", "chat"),
    ],
)
async def test_a_model_that_answers_with_words_and_pictures_is_what_the_catalog_says(server, http, model_id, kind):
    """OpenRouter only says that it does both, so the one Podium suggests for pictures would be offered for chats."""
    server.on("/api/v1/key", reply({"data": {}}))
    both = {"input_modalities": ["text", "image"], "output_modalities": ["image", "text"]}
    server.on("/api/v1/models", reply({"data": [{"id": model_id, "architecture": both}]}))
    [model] = complete("openrouter", await list_models(http, server.target("/api/v1", preset="openrouter")))
    assert model.kind == kind


async def test_xai_without_its_second_list_still_has_the_models_to_chat_with(server, http):
    server.on("/v1/language-models", reply({"models": [{"id": "grok-4.5", "output_modalities": ["text"]}]}))
    server.on("/v1/image-generation-models", reply({"error": "Not allowed for this key"}, 403))
    models = await list_models(http, server.target("/v1", preset="xai"))
    assert [model.id for model in models] == ["grok-4.5", "grok-voice-transcribe-2.0"]


async def test_nvidia_makes_pictures_at_an_address_that_podium_does_not_ask(server, http):
    server.on("/v1/chat/completions", reply({"error": "Nothing asked"}, 400))
    server.on("/v1/models", reply({"data": [{"id": "black-forest-labs/flux_2-klein-4b"}, {"id": "z-ai/glm-5.3"}]}))
    models = complete("nvidia", await list_models(http, server.target("/v1", preset="nvidia")))
    assert [model.kind for model in models] == ["other", "chat"]


@pytest.mark.parametrize(
    ("model_id", "kind"),
    [
        ("gpt-transcribe", "transcription"),
        ("whisper-large-v3-turbo", "transcription"),
        ("Systran/faster-whisper-small", "transcription"),
        ("voxtral-mini-transcribe-3-1", "transcription"),
        ("gpt-4o-transcribe-diarize", "other"),
        ("gpt-realtime-whisper", "other"),
        ("gpt-live-transcribe", "other"),
        ("gpt-4o-mini-tts", "other"),
        ("gpt-image-2.6-flare", "image"),
        ("models/gemini-nano-banana-3", "image"),
        ("grok-imagine-video", "other"),
        ("text-embedding-3-small", "embedding"),
        ("gpt-6.2-sol", None),
        ("llama-3.3-70b", None),
    ],
)
def test_a_name_tells_what_cannot_chat(model_id, kind):
    assert kind_by_name(model_id) == kind
