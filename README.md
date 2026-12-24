# Podium

Your own chat app for any model. Podium runs on your computer, talks directly to the provider or the local model you
choose, and keeps your chats in one folder that belongs to you.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/chat-dark.png">
  <img alt="A chat in Podium, with a reply that uses a table and code" src="docs/images/chat.png">
</picture>

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and, to build the interface once,
[Node 24](https://nodejs.org).

```bash
uv tool install --managed-python --python 3.13 --compile-bytecode git+https://github.com/RogerFlores3113/podium
```

```bash
podium
```

Your browser opens, and Podium offers what it found: keys in your environment, Ollama, LM Studio. Otherwise paste a
key, and Podium recognises whose it is. There is no account, no database server and no Docker.

`uv tool upgrade podium-chat` gets a newer version. When there is a
[release](https://github.com/RogerFlores3113/podium/releases), you can install the address of its `.whl` file instead,
which needs no Node. In Chrome and Edge you can install the page as an app with its own window.

## Any model

| | |
| --- | --- |
| **With a key** | OpenAI, Anthropic, Google Gemini, OpenRouter, xAI, DeepSeek, Mistral, Groq, Perplexity, Together AI, Fireworks AI, Cerebras, Hugging Face, Cohere, Moonshot AI, Z.ai, NVIDIA, DeepInfra, Azure OpenAI, Ollama Cloud |
| **On your computer** | Ollama, LM Studio, llama.cpp, vLLM, LiteLLM |
| **Anything else** | Any address that speaks Chat Completions, Responses, Anthropic Messages, Gemini Interactions or Ollama's own API |

The list of models comes from the provider while you use it, with sizes and prices. A new model is there on the day it
comes out, and one that no list knows can be typed in. You choose the model and how hard it thinks for each message,
and you can ask up to four models the same question and go on with the best answer.

## What it does

- **Chats** that you can stop, edit, try again with another model, branch and find again. Every version of a reply is
  kept. A reply goes on when you close the window, and is there when you come back.
- **Reading**: code with colours, tables, maths, diagrams, thinking and tool steps you can open, sources. Pages,
  drawings and documents that a model wrote open beside the chat.
- **Files**: pictures, PDFs, Word, Excel, PowerPoint, EPUB, notebooks, text and code, in a message, in a project or in
  your library.
- **Projects** with their own instructions and files, **memories** you can read and change, **prompts** behind `/`, and
  **skills** that a model loads when they fit.
- **Tools**: web search (the provider's own, DuckDuckGo, Tavily, Brave, Exa or your SearXNG), reading pages, searching
  your files and earlier chats, Python in a sandbox. What can change something asks first.
- **Pictures**: ask for one in any chat, and then for changes. Whichever model you talk to hands the drawing to the
  picture model you chose.
- **Dictation**: speak instead of typing. A transcription model writes it down, at a provider or on your own computer.
- **Costs**: what each model read, wrote and cost, today, in 30 days and in all.

<kbd>⌘ K</kbd> finds every chat, setting and command, and <kbd>⌘ /</kbd> shows all shortcuts. On Windows and Linux it
is <kbd>Ctrl</kbd>.

## MCP, in both directions

**Podium uses tool servers.** In Settings, Tools, paste what a server's README shows: a config file, a command or an
address. Podium shows the exact command before it runs, signs in where a server wants that, and asks before each new
tool is used. A tool that changes later asks again.

**Other apps use Podium.** In Settings, Other apps, copy one line into Claude Code, Claude Desktop, Cursor, Codex or any
app that speaks MCP. They can then search your chats, files and memories, and ask your models. You switch each of these
on by itself.

## Your data

```bash
podium where
```

prints the folder with everything: one SQLite file, your files, and the key that encrypts your API keys.

```bash
podium backup
```

puts all of it into one file, and `podium restore <file>` brings it back. In Settings, Your data, you can import the
export of ChatGPT or Claude and take out everything as Markdown and JSON.

Podium sends nothing anywhere except to the models, search engines and tool servers you connected.

## Make it yours

Podium is made of modules. In Settings, Modules, you can switch off what you do not need, and it is gone: no button, no
shortcut, no tool. One JavaScript file in a folder adds a module of your own, without a build. See
[Your own modules](docs/modules.md). There are eight themes, and every shortcut can be changed.

## From other computers

Podium only listens on your own computer. To reach it from others, choose a password first:

```bash
PODIUM_PASSWORD='a long one' podium --host 0.0.0.0
```

The connection is not encrypted, so do this in a network you trust, for example Tailscale. Add the name you reach it by
to `PODIUM_ALLOWED_HOSTS`.

It also runs in a container. Local models of the same computer are then at `http://host.docker.internal:11434`. On Linux,
Ollama has to be started with `OLLAMA_HOST=0.0.0.0` for that. Tool servers that need Node do not run inside.

```bash
PODIUM_PASSWORD='a long one' docker compose up
```

All settings from the environment are in [.env.example](.env.example).

## Good to know

- Search finds whole words, and the last one also by its beginning. It does not find a word in the middle of a Chinese
  or Japanese sentence.
- Traffic to models goes through the proxy in `HTTPS_PROXY`, if there is one. For a model server in your home network,
  add its address to `NO_PROXY`. Web search and reading pages do not use the proxy.
- Pages that a model wrote run without access to the network or to Podium. In Chrome and Edge that also holds for
  WebRTC. Other browsers do not offer a way to forbid that yet.

## Work on Podium

```bash
git clone https://github.com/RogerFlores3113/podium && cd podium && uv sync --all-extras
```

```bash
npm --prefix frontend ci && npm --prefix frontend run build && uv run podium
```

For work on the interface run `npm run dev` in `frontend` beside a running Podium. A pretend provider is included, so
nothing here needs a key:

```bash
uv run python -m tests.fakes.playground --port 8199
```

| Check | Command |
| --- | --- |
| Backend tests | `uv run pytest -n auto`. For Postgres too: `docker compose up -d db`, then set `PODIUM_TEST_POSTGRES` as in [.github/workflows/test.yml](.github/workflows/test.yml) |
| Interface tests | `npm test` and `npm run check` in `frontend` |
| Types of the API | `npm run types` in `frontend`, after a change of the API |
| Time that Podium itself adds | `uv run python -m scripts.measure` |
| Search quality | `uv run python -m scripts.eval_retrieval` |
| Newer model catalog | `uv run python -m scripts.update_catalog` |

How it fits together is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and why it was built this way in
[docs/plans/podium-harness.md](docs/plans/podium-harness.md).

## The hosted version

Podium started as a multi-tenant assistant on AWS. What that took and taught is in
[The version that ran on AWS](docs/aws-deployment.md). The hosted mode still exists, with accounts, guests, Postgres, S3
and KMS. It is [paused](docs/PAUSED.md) to save money.
