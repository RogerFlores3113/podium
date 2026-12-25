# Podium as a personal model harness

Status: approved for autonomous execution on 2026-12-24 ("iterate until the task is
complete to a high standard of quality, with no further input from me"). This document
is still the contract. Decisions that changed while building are corrected here and marked
"Changed"; the reasons stand in `docs/plans/podium-harness-done.md`.

## 1. Problem

Podium is a hosted, multi-user assistant built around one provider. The goal is now a
personal chat harness: plug in any provider or local model, get a clean and fast chat
app, connect tools over MCP, and let other AI apps reach Podium over MCP. ChatGPT
desktop is the reference for features, Claude desktop the second one.

What stands in the way today, measured on this branch before any change (method in
section 8):

| Finding | Evidence |
|---|---|
| The reply is held back by a hidden second model call | In the default "balanced" mode the browser waits 2.5 s after the last word (with a 2.5 s mock critic), then a rewritten answer the reader never saw is saved |
| The browser cannot keep up with a fast model | 2,000 tokens at 4 ms each: main thread busy 13.8 s of 14.2 s, 10.5 fps, one freeze of 3.6 s, input locked throughout |
| It is not bring-your-own-model | Four hard-coded models. Embeddings, critic and memory extraction always call OpenAI. The app will not start without an OpenAI key, Postgres and Redis, and cannot be imported offline |
| A key leaks to another company | With a Claude model selected, the critic sends the server's OpenAI key to `api.anthropic.com` as `x-api-key` (reproduced) |
| Replies and history are clipped | 1,500 or 600 output tokens, 2,000 tokens of history, 5 messages a minute |
| Table stakes are missing | No stop, edit, regenerate, copy, branches, search, projects, reasoning, highlighting, images or non-PDF files; tool steps vanish on reload |
| The UI is one screen of fixed parts | No way to turn a feature off, move it or add one |

The AWS deployment was torn down on 2026-08-01 but is meant to come back:
`docs/PAUSED.md` keeps a database snapshot with real accounts and chats. Whatever we
build has to be able to restore it.

## 2. What we are building

One command starts Podium on your computer, opens the browser and works with whatever is
there: a key in your environment, a pasted key, Ollama, LM Studio, or any address that
speaks a common protocol. No account, no Docker, no database server, no OpenAI key.

The same code still runs the hosted, multi-user version.

| Area | What a person can do |
|---|---|
| Models | Use a key from the environment, a pasted key, Ollama, LM Studio, llama.cpp, vLLM or any address. See the live model list with context size and price. Pick model and effort per message. Compare up to four models on one question |
| Reading | Streamed Markdown with highlighted code, tables, maths and diagrams. Thinking and tool steps as quiet rows that open. Sources. Time, tokens and cost on request |
| Writing | Drafts kept per chat, files by paste, drop or button, long pastes become a file, `/` for prompts and skills, quote a selection, queue a message while a reply runs, dictate |
| Changing course | Stop at once. Edit, try again with any model, keep every version, branch into a new chat |
| Finding | Chats by date, pinned, archived, in projects. Search titles and text of everything with one shortcut. Delete with undo |
| Knowing you | Custom instructions, project instructions and files, memories you can read, change and switch off per chat |
| Tools | Web search with the provider's own search or an engine you choose, reading pages, files, past chats, memories, making and changing pictures, and any MCP server. A tool that can change something asks first |
| Side panel | Code, documents, HTML and SVG open beside the chat, with a preview that cannot reach the network |
| Your data | Import from ChatGPT and Claude, export as Markdown or JSON, back up with one command, temporary chats |
| Other apps | Podium is an MCP server: Claude, Cursor or Codex can search your chats, files and memories, and ask your models |
| The interface | Themes, text size, shortcuts you can change, every feature can be switched off, your own modules from a folder. Installable as an app window |

Left out on purpose: personas, tone sliders, thumbs up and down, voice and video calls, PIN
locks, background agents, a native desktop shell. None of them make a clean chat better.

## 3. Decisions

### 3.1 Local first, hosted kept

| Option | For | Against |
|---|---|---|
| Local only, delete the hosted parts | Least code | Throws away the paused deployment and its data |
| Hosted only, improve it | Least change | Not "my own harness"; needs accounts, Postgres and Redis to say hello |
| **Both, through a few narrow seams** | One command locally, hosted can still return | Two configurations to test |

A mode decides three things: who the user is (the one local user, or a Clerk or guest
token), where secrets are encrypted (a key file, or KMS) and where files live (a folder, or
S3). Hosted also switches off what is only safe on your own computer: starting MCP programs,
modules from a folder, and addresses inside the network. The rest of the code never asks.

Changed: `podium` only runs in local mode. With `PODIUM_MODE=hosted` or `CLERK_JWKS_URL` it
says how hosted Podium is started, and ends. The ASGI app that ECS runs picks hosted when
`CLERK_JWKS_URL` is set. A deployment that forgets it does not fall open: in local mode nobody
gets in without the code that `podium` prints or the password, and foreign names in `Host` are
refused. The command `podium` also refuses to listen on another interface without a password.

`DATABASE_URL` is read only in hosted mode. Developers often have one in their shell or in
the folder they happen to be in, and Podium must not write to it. Local mode uses
`PODIUM_DATABASE_URL` if you want something other than the default file. For the same reason a
`.env` file counts only in the data folder, never in the current one.

### 3.2 SQLite by default, Postgres when hosted

One set of SQLAlchemy models on both. A spike with 4,000 messages measured 2.4 ms to write a
turn, 3.4 ms to load a branch and 7 ms to search on SQLite, and 3.1, 3.6 ms on Postgres.

- New local databases are created from the models and stamped with the newest migration.
  Existing databases, local or hosted, move forward through Alembic. The six old migrations
  stay as they are; they only ever run on Postgres.
- The first new migration carries the old data over: flat rows (`user`, `assistant`,
  `tool`) fold into message trees, `api_keys` become connections, documents become files.
  Keys that can no longer be decrypted (the KMS key is gone) show as "Enter the key again".
- Full-text search is built in on both (FTS5, `tsvector`). Meaning-based search is added on
  top when an embedding model is configured. Vectors are stored with the name of the model
  that made them, so changing the model never mixes them.

### 3.3 Our own provider adapters instead of LiteLLM

| Option | For | Against |
|---|---|---|
| Keep LiteLLM | Long provider list | 2.2 s of import, a second loop for the Responses API anyway, no access to what makes each provider good, hides wire errors |
| Vendor SDKs | Typed, maintained | One per vendor, still nothing for the other fifteen, own connection pools |
| **Five small adapters over one pooled `httpx2` client** | Fast, exact, testable with recorded bytes | We own the wire formats |

Nearly every provider speaks one of five protocols: OpenAI Chat Completions, OpenAI
Responses, Anthropic Messages, Gemini Interactions, Ollama. A connection is a preset (or
"any address") plus a protocol, a key and optional headers.

Rules that come from reading the vendors' own SDKs and specs:

- Send only what the user set. Most 400s come from parameters a client adds to be safe. On
  a 400 that names a field we sent, drop it, retry once, remember it for that model.
  Changed: what can be different next time, such as a value the model does not have, is
  left out of this one request only. The rest is remembered until the model list is read again.
- A stream that ends without the protocol's own end marker is an interrupted reply. It is
  kept, marked, and none of its tool calls run.
- Reasoning goes back exactly as it came (signatures, encrypted items, tool-call extras),
  and only to the model that made it. Claude's newest models tie it to everything before it,
  so the system prompt and tool list stay byte-stable within a chat, and anything that
  changes (date, memories) travels with the newest user message and is stored with it.
- Ollama is spoken to natively, because its OpenAI-compatible endpoint cannot set the
  context size and drops old messages silently at 4,096 tokens on most laptops.
- Split streams on `\n` bytes ourselves. The client's line reader also splits on U+2028, which
  cuts JSON in half.
- Model names, context sizes and prices come from the provider's own list where it has them,
  completed from a snapshot of models.dev (MIT) that ships with Podium. A model that is in
  neither can still be typed in by hand.

### 3.4 Replies are produced on the server, not in the browser's request

A send starts a run: a task that talks to the model, runs tools, waits for approvals and
saves as it goes. The browser follows its events. Reloading, closing the lid or losing the
network does not lose the reply: a browser that connects gets everything so far, then what
follows. Stop is an explicit call. The first token is sent at once, after that text is sent
at most 60 times a second.

One POST answers with the event stream, so nothing is added to the time to first token. One
run can hold several replies (compare), all on one connection, because browsers allow only
six per site.

### 3.5 Messages are a tree of typed parts

Every message has a parent. Editing or regenerating adds a sibling; the chat remembers which
leaf is showing. A message is a list of parts (text, reasoning, tool call, file, sources),
which is what makes tool steps and reasoning survive a reload. A plain-text copy is kept for
search, copy and export.

### 3.6 Tools, MCP client and MCP server

A tool is one small record: name, description, input schema, a function, and a rule (`allow` or
`ask`). Built-in tools and tools from MCP servers are the same thing to the rest of Podium.

**Client.** Built on the official `mcp` SDK (2.4) rather than our own implementation, wrapped in
one task per server that connects, reconnects and never lets a broken server hold up a chat.

- Servers are added by pasting what their README shows: a config file, an address, a command
  line. The exact command is shown and has to be confirmed before it runs the first time, and
  again when it changes.
- Per tool: Ask, Always allow, Off. New tools ask. A tool whose description or schema changes
  after it was allowed asks again, because that is how a trusted server turns on you.
- A call that lost its connection is never repeated on its own. The model is told that it may
  have run.
- Changed: once a chat holds texts from elsewhere (a page, a file, an answer of a tool), reading a
  page at an unknown address and saving a memory ask as well, although their rule allows them. A
  text can give the model orders, and these two could carry words out or into every later chat.
- When the definitions of MCP tools take more than 12,000 tokens (changed: the same for every model,
  because it is the cost and the distraction that count), the model gets a tool to find them instead
  of all of them.

**Server.** `/mcp` (Streamable HTTP) and `podium mcp` (stdio) offer search_chats, read_chat,
search_files, search_memories, save_memory, list_models, ask_model and the saved prompts. Each can be
switched off, and ask_model is off at first because it can cost money. `/mcp` is off until switched on and
needs a token made in Settings. `podium mcp` runs on the same computer as the same person, so it needs
neither. A memory saved from outside waits until it is accepted.

### 3.7 Vite and React instead of Next.js

| Option | For | Against |
|---|---|---|
| Keep Next.js as a server | No rewrite of routing | A second server to run on your computer for an app that has no server rendering |
| Next.js static export | Familiar | No `/c/<id>` routes without knowing the ids, Clerk's Next package needs a server |
| **Vite single-page app, served by FastAPI** | One process, one origin, no CORS, small bundle, instant dev server | The site moves away from Vercel |

Changed: hosted Podium serves its interface itself too, so there is one address, no CORS and one
thing to deploy. `CLERK_JWKS_URL` is all it needs to know about accounts: its host is Clerk's
address for the page, and Clerk's public key is only that host in another spelling. On Vercel
stays a page that says Podium is paused.

### 3.8 Markdown is parsed as it arrives

Measured on an 8,000-token reply with code, tables and lists, two tokens per update. "Pulled back"
is text that was shown and then changed or vanished under the reader, in a document made of hard cases.

| Option | Time per update | Pulled back |
|---|---|---|
| `react-markdown`, whole reply each time (today) | 13.0 ms, 22 ms near the end | 462 characters |
| `streamdown` | 1.4 ms | not measured on the hard cases |
| **`marked` as tokenizer, finished blocks kept, our own React renderer** | **0.2 ms** | 18 characters |

The renderer turns tokens into React elements and never into an HTML string, so there is nothing
to sanitise. A small step before the parser closes what is still open (`**bold`, half a link, half a
table), so text does not flip while it is written. A finished message is rendered from the complete
text with the same renderer.

### 3.9 The interface is a registry of modules

The shell knows only named slots (sidebar, composer, message actions, message parts, code
blocks, side panel, settings pages, commands). Every feature is a folder that fills slots, and
all but ten, without which Podium would be no chat app, can be switched off in Settings. The chat
itself is built the same way, so there is one way to add something.

| Option | For | Against |
|---|---|---|
| Feature flags in fixed screens | Quick | Every feature touches every screen |
| Micro-frontends, runtime federation | Fully independent parts | Heavy, slow to load, no need for it in one repo |
| **Compiled modules, plus your own from a folder** | Typed, fast, tested together; a file in `modules/` adds yours without a build | The module interface becomes something to keep stable |

### 3.10 Look

Podium's warm paper and espresso, with talent-tracker's rules: colour marks state only, one
primary button per view, tokens for every value, settings save themselves, short plain words.

- The gold stays as the fill of the one primary button, now with dark ink on it (7.2:1; white on
  gold was 2.7:1). Text, links and focus use a deeper amber (5.4:1).
- Two tokens differ from talent-tracker for that reason: `--fill` and `--fill-text`.
- Themes: Podium light and dark, plus talent-tracker's Sunset, Forest, Ocean, Midnight and
  Classic. A test holds every theme to the same tokens and to 7:1 for text and 4.5:1 for the rest.
- Plain CSS with tokens instead of Tailwind classes: themes and your own modules can rely on
  names, and a test can reject hard-coded values.

### 3.11 Security

What can go wrong on a personal computer, and what stops it:

| Threat | Answer |
|---|---|
| A website you visit talks to Podium on localhost | Listens on 127.0.0.1 only. Requests with a foreign `Host` or `Origin` are refused. Sessions are bearer tokens, not cookies, because cookies are shared by every port on localhost |
| Another program or person on the computer | Every request needs a session. The browser gets one through a one-time code from `podium`. The data folder and key file are readable by you only |
| A stolen database file | Keys, headers and sign-ins are encrypted (changed: with Fernet, which is AES-128-CBC with HMAC-SHA256 and leaves nothing to get wrong, or with KMS when hosted) with a key that is not in the database. The API never returns a key, only its last four characters |
| A key ends up at the wrong company | A key belongs to one connection and is only sent to its address. Changing the address asks for the key again. A test watches every request a chat makes |
| Text from a page, file or tool gives the model orders | Changed: tools of MCP servers ask first. Podium's own only ask once a chat holds such a text, before they open an unknown address or save a memory. Pictures from the web are not loaded, because their address can carry text away. Links show where they lead |
| HTML written by a model | Runs in a sandboxed frame without an origin, under a policy that allows no network. Changed: except to single sites that the person allows for the pages of a chat. WebRTC ignores such a policy, so a `Connection-Allowlist` closes it where the browser knows this header (Chrome and Edge) |
| Hosted: people reach the server's own network | Only https to public addresses, checked after the name is resolved. No MCP programs, no modules from a folder. Limits per guest |

`podium --host 0.0.0.0` needs a password, so nothing is shared with a network by accident.

### 3.12 Packaging

A Python package with the built interface inside. `uv tool install` puts `podium` on the path;
from a clone, `uv run podium` does the same. No Node on the user's computer, no second process.
Changed: on PyPI the name `podium` belongs to another project, so the package is `podium-chat`. It
builds the interface while it is made, so installing from the repository's address works and needs
Node, while the package of a release does not.

| Option | For | Against |
|---|---|---|
| Electron or Tauri app | An icon, no browser | A second toolchain, signing, updates; 100 MB and more for Electron |
| Docker only | Same everywhere | A daemon to install; cannot reach local models or start MCP programs easily |
| **A command that opens the browser, installable as an app window** | Small, quick to start, works with every browser and local program | The first start happens in a terminal |

Data lives in the usual place for each system (`~/.local/share/podium`,
`~/Library/Application Support/podium`, `%LOCALAPPDATA%\podium`), or `PODIUM_DATA_DIR`. A second
`podium` finds the first one and opens it. `docker compose up` stays for those who want it.

### 3.13 Pictures and dictation

Added on 2026-12-24, after a comparison with ChatGPT's desktop app: what somebody who comes from there
misses first is asking for a picture in any chat, and speaking instead of typing.

A chat model rarely draws or listens itself, and the ones that do are not the ones people chat with. So both
go through a second model, of any connection:

| | Option | For | Against |
|---|---|---|---|
| Pictures | **A tool, `create_image`** | Works with every chat model that calls tools. A person just asks. Changing a picture is the same tool with the name of the picture | A model has to understand that a picture is wanted |
| | A button that turns the message box into a picture form | Certain | A second way to write, and "now with a red hat" does not work in the chat |
| | OpenAI's built-in picture tool | No second request | One provider only |
| Dictation | **Record in the browser, send the recording to a transcription model** | Every browser, any provider, a model on this computer too | The words come after speaking, not while |
| | The browser's own speech recognition | Words appear while speaking | Chrome sends the voice to Google without saying so, Firefox has none |
| | A live connection to a provider | Words appear while speaking | A protocol of its own for each provider |

- Adapters get two more functions, `draw` and `transcribe`. One module holds what OpenAI and its many copies
  have in common, with a small record for those that differ (xAI, Together, OpenRouter, Cohere, Z.ai). Gemini uses
  its own. A picture that lies at an address is fetched without the key, and never from the network around Podium.
- Two settings, "Pictures use" and "Dictation uses". Without a model there is no tool and no microphone.
  The first connection that brings such a model is chosen for it, visible on the page of models and one click
  to switch off. That can also be a connection whose list got one later. Once there was such a model, nothing is
  chosen again, so a person who switched it off is left alone. A choice goes with its connection.
- A picture is kept as a file of the chat, under a name the model gives it, and shown in the reply. The model
  sees it too and can go on from it. OpenAI is asked for WebP: a PNG has ten times the size, and it goes out
  again with every later message. Of older messages the newest 20 pictures go along, or 20 MB of them, because
  providers refuse the whole chat over more. Of the others the model hears the name, and can still change them.
- From the sixth picture of a reply on the person is asked first. A page can talk a model into going on without
  end, a small model does so by itself, and each picture costs money.
- A recording is never stored on the server. Models on this computer or network get WAV, the only form Ollama and
  whisper.cpp read. Everyone else gets what the browser records, which is eight times smaller, and WAV when they
  refuse that.
- A recording that could not be written down stays in the window until it was tried again or thrown away. Leaving
  the chat ends it, and its words wait in the box they were meant for. Nothing said is lost.
- Guests chat on the key of the server, so they have neither.

### 3.14 What goes away

- The critic pass. It made every reply slower and saved text the reader never saw.
- LiteLLM, tiktoken, slowapi, Redis, arq (and `arc`, a typo of it) and the separate worker. Work in
  the background runs in the same process and is found again from the database after a restart.
- PyMuPDF (its licence is AGPL), replaced by pypdfium2.
- pgvector for new data. Vectors are plain bytes compared with numpy, the same on both databases:
  a personal library is thousands of passages, not millions. The package stays only because two old
  migrations import it.
- Next.js, Tailwind, `react-markdown`.
- The recruiter-themed tool descriptions, the 2,000-token history, the 1,500-token reply cap.

## 4. Data

Every row has an owner (`user_id`, `"local"` on a personal computer). The browser makes the ids
of chats and messages, so a send can be shown before the server answers and repeated without harm.

| Table | Holds |
|---|---|
| `users` | Settings as one JSON value |
| `connections` | Where models come from: preset, protocol, address, encrypted key and headers, the last good model list, fields a model refused |
| `projects`, `prompts`, `skills`, `memories` | What their names say. A skill is a `SKILL.md` folder |
| `conversations` | Title, project, pin, archive, the leaf being shown, the composer's settings |
| `messages` | The tree: parent, role, status, parts, plain text, model, usage, error, what the provider wants to see again |
| `files`, `chunks` | Files with extracted text, and passages with optional vectors |
| `mcp_servers`, `sign_ins` | Tool servers, their rules, their encrypted sign-ins |
| `api_tokens`, `secrets` | Tokens for other apps (hashed), keys for search engines (encrypted) |
| `usage_days` | What each model read, wrote and cost, by day. It stays right when chats are deleted |
| `imports` | One row per imported file, so it can be taken back |

## 5. Contracts

The parts of Podium meet at five interfaces. Each is one file, and everything else can change behind it.

| Contract | File | Between |
|---|---|---|
| Provider events | `app/providers/base.py` | Adapters and the run engine |
| Tools | `app/tools/base.py` | Built-in tools, MCP and the run engine |
| Parts and frames | `app/runs/parts.py` | The run engine and the browser |
| HTTP API | OpenAPI at `/api/openapi.json`, types generated into `frontend/src/api/schema.ts` | Backend and frontend |
| Modules | `frontend/src/core/module.ts` | The shell and every feature |

**Provider events.** Text, reasoning, tool call started and ready, provider search, sources, image,
usage, learned, done. A stream that stops without `done` is an error.

**Frames.** Server-sent events with JSON. `snapshot` always comes first and holds everything so far;
then `part` (put this part at this place), `text` (append), `message` (finished, as saved), `title`,
`end`.

**API.**

| Path | What |
|---|---|
| `GET /api/welcome`, `POST /api/session`, `POST /api/guest/session`, `GET /api/me` | Signing in; everything the shell needs to start |
| `POST /api/runs`, `GET /api/runs`, `GET /api/runs/{id}/events`, `POST /api/runs/{id}/stop`, `/answer` | Sending, following, stopping, allowing a tool |
| `GET, DELETE /api/chats`, `GET, PATCH /api/chats/{id}`, `POST /api/chats/delete`, `/change`, `/{id}/copy`, `GET /api/search` | The list, one chat with its whole tree, changes to one or many, branching, finding |
| `GET /api/presets`, `GET /api/connections/detect`, `GET, POST, PATCH, DELETE /api/connections`, `/{id}/refresh`, `/{id}/load` | Models |
| `GET, POST /api/files`, `GET /api/files/all`, `GET, PATCH, DELETE /api/files/{id}`, `/{id}/content`, `/{id}/text`, `/{id}/use` | Files |
| `POST /api/dictation` | Spoken words as text. The recording is not kept |
| `/api/projects`, `/api/prompts`, `/api/skills`, `/api/memories` | One list each, with the usual verbs |
| `PATCH /api/settings`, `GET /api/tools`, `GET /api/secrets`, `PUT, DELETE /api/secrets/{name}` | Settings, built-in tools and their rules, search keys |
| `/api/mcp/servers`, `/read`, `/{id}/restart`, `/{id}/sign-in`, `/{id}/log`, `/api/mcp/share`, `/api/tokens` | MCP in both directions |
| `POST, GET, DELETE /api/imports`, `GET /api/export`, `GET /api/chats/{id}/export` | Data in and out |
| `GET /api/usage`, `GET /api/modules` | What models cost, and modules of your own |
| `/mcp` | The MCP server |

Errors always look like `{"error": {"kind", "message", "detail"}}`. `message` is a sentence for the
person, `kind` is for code.

**Modules.** A module is an object with an id, a name and what it puts into the slots: sidebar rows,
pages, settings pages, composer buttons and menus, message actions, renderers for part types and code
languages, side panel views, commands with shortcuts, themes. Switched off means gone: no button, no
shortcut, no tool, no line in the prompt.

## 6. Files

Backend (`app/`):

| Path | Change |
|---|---|
| `config.py`, `errors.py`, `auth.py`, `models.py`, `main.py`, `services/encryption.py` | Rewritten |
| `paths.py`, `appkey.py`, `db.py`, `schema.py`, `search.py`, `guard.py`, `addresses.py`, `pace.py`, `jobs.py`, `housekeeping.py`, `runtime.py`, `pages.py`, `cli.py`, `launch.py` | New: data folder, key file, database, migrations at start, full-text search, request checks, calls to addresses a stranger chose, limits, background jobs, clearing away, process state, serving the interface, the `podium` command |
| `api/` | New, replaces `routers/`, `schemas.py`, `limiter.py` |
| `providers/` | New: `base.py`, `http.py`, `openai_chat.py`, `openai_responses.py`, `openai_media.py`, `anthropic.py`, `gemini.py`, `ollama.py`, `presets.py`, `catalog.json`, `discovery.py` |
| `runs/` | New, replaces `services/agent.py`, `llm.py`, `critic.py`, `tokens.py`: `manager.py`, `reply.py`, `context.py`, `feed.py`, `parts.py`, `titles.py` |
| `tools/` | Rewritten: web search, reading pages, files, past chats, memories, skills, pictures, Python (hosted sandbox) |
| `mcp/` | New: `hub.py`, `connection.py`, `programs.py`, `tools.py`, `paste.py`, `sign_in.py`, `server.py`, `stdio.py`, `tokens.py` |
| `services/` | New: `connections.py`, `chats.py`, `files.py`, `extract.py`, `retrieval.py`, `memories.py`, `projects.py`, `prompts.py`, `skills.py`, `imports.py`, `exports.py`, `backup.py`, `usage.py`, `guests.py`, `keys.py`, `web.py`, `user_settings.py`, `media.py`, `storage.py` and a few more. Deleted: `ingestion.py`, `worker.py`, `guest_auth.py`, `memory.py` |
| `migrations/` | Moved from `alembic/`. The six old migrations unchanged, one new |
| `eval/` | Kept, pointed at the new retrieval code |

Frontend (`frontend/`): Next.js project replaced by Vite.

| Path | What |
|---|---|
| `src/core/` | Module registry, slots, commands and shortcuts, settings, routing |
| `src/api/` | Generated types, client, run stream |
| `src/chat/` | Message tree, transcript, composer, streaming |
| `src/markdown/` | Incremental parser, renderer, code highlighting |
| `src/ui/` | Buttons, menus, dialogs, fields, toasts, tokens and themes |
| `src/shell/` | The frame with its slots, and the door |
| `src/modules/*` | One folder per feature: chats, models, search, files, projects, prompts, skills, memory, web, tools, share, preview, diagrams, quote, compare, pictures, python, dictation, voice, notify, usage, appearance, shortcuts, modules, data and a few more |

Also: `pyproject.toml`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `.github/workflows/*`, `infra/`
(no worker, no Redis), `README.md`, `CLAUDE.md`, `docs/ARCHITECTURE.md` and `docs/aws-deployment.md` (new),
`docs/PAUSED.md`, tests.

## 7. Done means

Each line is checked by a test or a measurement named in section 10.

1. With no key, no Docker and no database server, `podium` listens within 1 second and shows how to
   connect a model. Idle memory stays under 120 MB.
2. Podium adds at most 15 ms (median) before the provider gets the request, and at most 5 ms between
   the provider's first token and the browser's.
3. The composer is free within 50 ms of the last token. What is saved is what was shown.
4. 2,000 tokens at 4 ms each: 55 frames a second or more, no task longer than 50 ms, a typed letter
   shows within 33 ms (95th percentile).
5. A chat with 500 messages shows its newest messages within 150 ms.
6. Each of the five protocols passes the same suite against recorded bytes: text, reasoning, tools,
   pictures, usage, every kind of refusal, a cut stream.
7. During a chat no request leaves for any host but the chosen connection's.
8. Stop closes the provider's connection within 100 ms and keeps the text. Reloading during a reply
   shows all of it and goes on.
9. A tool that asks does not run before the answer. A tool that changed asks again.
10. Podium connects to a stdio and an HTTP MCP server. Another MCP client can use Podium with a token,
    gets 401 without one and 404 while sharing is off.
11. A switched-off module leaves no button, shortcut, tool or prompt text. A file in the modules
    folder adds a feature without a build.
12. Every theme defines the same tokens, with 7:1 for text and 4.5:1 for everything else that is read.
13. The main screens have no serious accessibility findings (axe), and sending, stopping, switching
    models, searching and allowing a tool work without a mouse.
14. No key appears in any API answer or log. A foreign Host or Origin, or a missing session, gets nothing.
    A preview reaches neither Podium nor any site that the person did not allow.
15. A Postgres database written by the old Podium opens in the new one with every chat, file, memory and
    its order intact.
16. A guest and a signed-in person can chat on hosted Podium, within the guest limits.
17. The first screen needs at most 150 kB of compressed JavaScript.
18. All tests pass on a clean machine without keys or network.
19. A chat with any model that calls tools can make a picture and change it by name. Without a picture model
    the tool does not exist.
20. Spoken words land at the cursor in the message box. The recording is gone afterwards. Without a
    transcription model there is no microphone.

## 8. How it is measured

A fake provider answers with scripted tokens at fixed times, so only Podium's own time is left.

- **Server time** (`scripts/measure.py`): 60 sends after a warm-up, on the same machine, reading the
  time at which the fake provider got the request and the time at which the client got the first text.
  Medians and 95th percentiles.
- **Browser** (`frontend/e2e/performance.spec.ts`): Chromium at 1280 x 800, 2,000 tokens at 4 ms each. Frames,
  long tasks and the delay from key press to next frame come from the browser's own performance records.
- **Start and memory**: from process start to the first good answer of `/api/health`; resident memory after
  30 idle seconds.

The "before" numbers in section 1 were made with the same fake provider and page against the old code.

## 9. Risks

| Risk | What we do about it |
|---|---|
| No provider could be reached while building this (closed network, no keys) | Adapters are written from the vendors' specs and SDK sources and tested with their exact bytes. Connecting makes a real request and shows the provider's own words when it fails. Refused fields are dropped and remembered |
| Everything changes at once | Contracts first, tests per layer, one end-to-end suite in a real browser, old data migrated in a test that uses the old schema |
| The old hosted parts cannot be tried against AWS and Clerk | They sit behind three small seams with tests against fakes. The completion report says what was not tried live |
| Model lists and prices age | Live lists first, the snapshot only fills gaps, one script refreshes it |
| `mcp` 2 is young | Pinned, used from two files only |
| A module from the folder is code in your page | Local mode only, only from your own data folder, listed in Settings with a switch |
| SQLite has one writer | Short writes behind one lock, WAL, measured at 2.4 ms per turn |

## 10. Tests

| Layer | Where | What |
|---|---|---|
| Units | `tests/unit/` | Every public function, one normal and one edge case at least. Database tests run on SQLite and, where a server is available, Postgres |
| Run engine | `tests/unit/test_runs.py` | A scripted model: streaming, stop, approvals, reconnecting, errors, long chats, branches |
| Protocols | `tests/providers/` | A fake server per protocol that sends the vendor's bytes, also split at every position |
| API | `tests/api/` | Every route: signed out, other people's rows, wrong input, the normal case |
| MCP | `tests/mcp/` | Real stdio and HTTP test servers, sign-in, a server that dies, tools that change |
| Migration | `tests/unit/test_schema.py` | Old schema with old rows to the new one, a failure half way, a newer database |
| Interface | `frontend/src/**/*.test.ts(x)` | Message tree, stream reducer, Markdown (every prefix of a document), registry, themes |
| End to end | `frontend/e2e/` | Built app, real server, fake provider: first run, chat, stop, reload, edit, tools, search, settings, keyboard, accessibility, speed |
| Retrieval | `tests/eval/` | The existing gate on frozen vectors |

Edge cases that must have a test: an empty reply, a cut stream, a tool call with broken arguments, two calls
with the same id, a stop before the first token, a send repeated after a lost connection, a key that can no
longer be read, a chat longer than the model's context, a file without text, an import run twice, a server that
never answers, IME input, a 2,000-line code block, a right-to-left message.
