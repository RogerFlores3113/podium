# How Podium is built

One Python process serves the interface, the API and the MCP server, talks to the models and does the work in the
background. The interface is a React app that the browser loads once. Why it was built this way, with the options that
were turned down, is in [plans/podium-harness.md](plans/podium-harness.md).

```
browser                         podium (one process)                              outside
┌────────────────────┐   POST   ┌──────────────────────────────────────┐
│ shell              │  /runs   │ api/ ──► runs/  one task per message │
│  modules fill its  │ ───────► │           │  ▲                       │   five protocols
│  slots             │ ◄─────── │           ▼  │  providers/ ──────────┼─► any model
│ chat/  api/  ui/   │  events  │         tools/ ─► mcp/ ──────────────┼─► tool servers
└────────────────────┘          │           │                          │
other apps ── /mcp ───────────► │ mcp/server.py                        │
            podium mcp ───────► │           ▼                          │
                                │ services/ ─► db.py (SQLite, Postgres)│
                                └──────────────────────────────────────┘
```

## What happens when you send a message

1. The browser makes the ids of the new messages, shows them at once and sends one `POST /api/runs`. The answer to it is
   the stream of events, so nothing is added to the time until the first word.
2. `runs/manager.py` saves the message and starts a task. The task belongs to the server, not to the request: you can
   close the window, and any other window can watch the same reply.
3. `runs/context.py` turns the chat into a request: instructions, the branch that is shown, files, memories, tools. It
   leaves out the oldest messages when the model cannot read everything.
4. The adapter for the protocol of the connection sends it. All adapters give back the same events
   (`providers/base.py`): text, thinking, a tool call, sources, usage, done. A stream that ends without `done` was cut
   off, and is shown that way.
5. `runs/reply.py` puts the events into parts, runs the tools the model calls, waits for your yes where one is needed,
   and asks the model again until it has answered.
6. `runs/feed.py` sends every change to the browsers that watch: the first word at once, then at most 60 times a second.
   A browser that comes later gets a snapshot first.
7. In the browser `chat/live-chat.ts` keeps the tree of messages, and `markdown/` parses only what is new and draws it
   with React elements, never with HTML from a model.

## Where things are

| Backend (`app/`) | |
| --- | --- |
| `cli.py`, `launch.py`, `paths.py`, `appkey.py` | The `podium` command, the data folder, and the key of this install |
| `main.py`, `runtime.py`, `guard.py`, `auth.py`, `pages.py` | The web app: what lives as long as the process, who may ask, serving the interface |
| `api/` | One file for each part of the HTTP API. They read a request, call a service and shape the answer |
| `runs/` | Replies: starting, following, stopping them, and what messages are made of |
| `providers/` | The five protocols, known providers (`presets.py`), their differences (`profiles.py`), model lists and prices |
| `tools/` | Built-in tools. Tools of MCP servers look the same to the rest of Podium |
| `mcp/` | Connections to tool servers (`hub.py`, `connection.py`), and Podium as a server (`server.py`, `stdio.py`) |
| `services/` | Everything else that has rules: files and their text, search, memories, projects, pictures, dictation, imports, backups |
| `db.py`, `models.py`, `schema.py`, `search.py`, `migrations/` | The database, its tables, moving old ones forward, full-text search |

| Interface (`frontend/src/`) | |
| --- | --- |
| `core/` | What every module can use: the registry with its slots (`module.ts`), commands and keys, addresses, stores |
| `api/` | The types of the API, made from the backend, and the one place that talks to it |
| `chat/` | The tree of messages, a running reply, the message box, and how a chat is drawn |
| `markdown/` | Reading and drawing text while it is written |
| `ui/` | Buttons, dialogs, menus and fields, and the colours of every theme |
| `shell/` | The frame. It knows slots, and no feature by name |
| `modules/` | One folder for each feature. It fills slots, and can be switched off unless it is `fixed` |

## Contracts

Podium's parts meet at a few places, and everything behind them can change.

| Between | Contract |
| --- | --- |
| A provider and the rest | `app/providers/base.py` |
| A tool and the rest | `app/tools/base.py` |
| Server and browser | `/api/openapi.json`, from which `frontend/src/api/schema.ts` is made. CI compares the two |
| A running reply and the browser | The frames in `app/runs/parts.py` and `frontend/src/chat/frames.ts` |
| A module and the shell | `frontend/src/core/module.ts` |

## Adding something

- **A provider** that speaks one of the five protocols: an entry in `providers/presets.py`. If it differs in details, a
  profile in `providers/profiles.py`.
- **A tool**: a `Tool` in `app/tools/`, listed where the others are in `app/tools/__init__.py`. Its line in `BUILT_IN`
  in `app/api/tools.py` puts it into Settings, where it can be switched off or made to ask.
- **A feature of the interface**: a folder in `frontend/src/modules/` that exports a `Module`, listed in
  `modules/index.ts`. Without a build it also works as [a file of your own](modules.md).
- **A theme**: a block in `frontend/src/ui/themes.css`, and its name in `frontend/src/modules/window/index.ts`. Tests
  hold it to the same colours as the others, and to enough contrast.
- **A setting**: a field in `services/user_settings.py`. Settings are one JSON value, so that needs no migration.
- **A table or column**: `app/models.py` and a migration. New local databases are made from the models, all others are
  moved forward when Podium starts.

## On your computer and hosted

The same code runs in two modes. The mode decides who the user is (you, or an account of Clerk or a guest), where
secrets are encrypted (a key file, or AWS KMS), and where files are (a folder, or S3). Hosted Podium also switches off
what is only safe on your own computer: programs as tool servers, modules from a folder, and addresses inside the
network. It keeps running replies in memory, so exactly one process may serve a database.

## What keeps it safe

- It listens on `127.0.0.1` and refuses requests with a foreign `Host` or `Origin` (`guard.py`). Sessions are tokens and
  not cookies, because every program on localhost shares cookies.
- A key belongs to one connection and goes to its address only. The API never gives a key back.
- The tools of a tool server ask until you allow them, and again after they changed. Podium's own run without asking,
  unless their rule in the settings says so. Once a chat holds texts from elsewhere, opening an unknown address and
  saving a memory need your yes, because such a text can give the model orders.
- Addresses that a page or a model chose are checked after their name is resolved (`addresses.py`), so they cannot lead
  into your network.
- Pages that a model wrote run in a frame without an origin and under a policy that allows no network but the sites you
  named (`preview_headers` in `app/pages.py`).
- Files are read in a separate process with limits and without secrets (`services/extract.py`).

## What keeps it fast

`uv run python -m scripts.measure` shows how much time Podium itself adds, in about a minute and without a key. The
browser has the same kind of test in `frontend/e2e/performance.spec.ts`.

- One pool of connections to providers stays open, so a message does not wait for a new one.
- A statement that runs with every message stands ready at the top of its module. Putting one together in Python takes
  longer than running it.
- Each statement makes one trip to the thread of SQLite, which the wait for a thread makes the slowest part of it
  (`_Cursor` in `db.py`). Never open a session inside another one: there are few connections, and one for writing.
- The messages of the chats used last stay in memory (`RunManager`). Loading a long chat takes longer than all else
  before a reply.
- The script of the first screen is smaller than 150 kB when it is packed, as other computers get it (`app/pages.py`).
  Pages, code colours, formulas and diagrams come when they are needed.
- While a reply is written, only its last block is parsed and drawn again, once per frame.
