# Podium as a personal model harness: done

What was built from [podium-harness.md](podium-harness.md), what turned out differently, and what is not proven.
Finished on 2026-12-24.

## 1. What there is now

`podium` starts one process, opens the browser and talks to any model: 20 providers with a key, 5 runtimes on your own
computer, or any address that speaks one of five protocols. No account, no database server, no Docker, no OpenAI key.

| Area | Built |
|---|---|
| Models | Live lists with context, price and size. Model and thinking level per message, favourites, up to four models at once, a model for small jobs and one for search by meaning |
| Chat | Stop, edit, try again with any model, every version kept, branches, waiting messages, drafts, quotes, temporary chats. A reply goes on without the browser and is there when it comes back |
| Reading | Markdown while it is written, code, tables, maths, diagrams, thinking and tool steps, sources, reading aloud, a side panel with documents and safe previews |
| Knowledge | Projects, files (PDF, Office, EPUB, notebooks, pictures, any text or code), memories, prompts, skills, search in everything |
| Tools | Web search, reading pages, files, past chats, memories, Python in a sandbox, and any MCP server (stdio and HTTP, with sign-in) |
| Other apps | Podium is an MCP server, by address and as `podium mcp` |
| Data | Import from ChatGPT and Claude, export, `podium backup` and `podium restore` |
| Interface | 27 modules, 17 of them with a switch, own modules from a folder, eight themes, own shortcuts, narrow windows, keyboard only |
| Hosted | The same code with Clerk, guests, Postgres, S3 and KMS, in one container |

## 2. Before and after

Measured on the same machine with a provider that only pretends, so only Podium's own time counts.

| | Before | After | Goal |
|---|---|---|---|
| Until the provider gets the request, median | 42.3 ms | 12.5 ms | 15 ms |
| From the provider's first word to yours | about 6 ms | 1.0 ms | 5 ms |
| From the last word until you can go on | 2,521 ms (default mode, with a critic that takes 2.5 s) | 5.3 ms | 50 ms |
| Frames a second, 2,000 tokens at 4 ms | 10.5 | 60.1 | 55 |
| Longest freeze while a reply is written | 3,638 ms | none above 50 ms | 50 ms |
| From a key to its letter meanwhile, 95 % | typing was locked | 18.3 ms | 33 ms |
| Newest of 500 messages can be read | not measured | 87.5 ms | 150 ms |
| Start until it answers | 4.2 s for the import alone, after Postgres and Redis | 0.85 s | 1 s |
| Memory after 30 quiet seconds | 287 MB after the import alone, and a second process | 108 MB | 120 MB |
| Until a stop reaches the provider | there was no stop | 1.7 ms | 100 ms |
| First load of the interface, compressed | not measured | 147 kB of JavaScript | 150 kB |

`uv run python -m scripts.measure` and `frontend/e2e/performance.spec.ts` repeat this.

## 3. The list from section 7 of the plan

| | Result | Shown by |
|---|---|---|
| 1 Starts within a second with nothing installed | yes | `scripts/measure.py`, `e2e/first-run.spec.ts` |
| 2 At most 15 ms and 5 ms | yes | `scripts/measure.py` |
| 3 Free within 50 ms, saved is what was shown | yes | `scripts/measure.py`, `tests/unit/test_runs.py` |
| 4 Smooth while a fast model writes | yes | `e2e/performance.spec.ts` |
| 5 A chat with 500 messages opens at once | yes | `e2e/performance.spec.ts` |
| 6 One suite for all five protocols | yes, with recorded bytes | `tests/providers/` |
| 7 No request to anybody else | yes | every browser test watches, `tests/providers/test_http.py` |
| 8 Stop, reload | yes | `e2e/chat.spec.ts` |
| 9 A tool that asks waits, a changed one asks again | yes | `e2e/tools.spec.ts`, `tests/mcp/test_tools.py` |
| 10 MCP in both directions | yes, also with a real Claude Code | `tests/mcp/` |
| 11 A module that is off leaves nothing, a file adds one | yes | `e2e/modules.spec.ts` |
| 12 Every theme has every colour and enough contrast | yes | `ui/themes.test.ts` |
| 13 Accessible, usable without a mouse | yes: axe finds nothing serious | `e2e/accessibility.spec.ts`, `e2e/keyboard.spec.ts` |
| 14 No key leaks, no stranger gets in, previews are cut off | yes | `tests/api/`, `tests/unit/test_guard.py`, `e2e/preview.spec.ts` |
| 15 An old database opens with everything in it | yes, on made-up rows in the old schema | `tests/unit/test_schema.py` |
| 16 Guests and accounts can chat when hosted | yes, with tokens made for the test | `e2e/hosted.spec.ts`, `tests/api/test_accounts.py` |
| 17 At most 150 kB for the first screen | yes, 147 kB | `npm run build` |
| 18 Tests need no key and no network | yes | CI |

**Tests:** 4,234 for the backend on SQLite and Postgres, 806 for the interface, 30 in a real browser. All pass, here and in CI. Three backend tests are
skipped, because they say something about only one of the two databases.

## 4. What is different from the plan

Decisions that changed stand in the plan itself, marked "Changed". The bigger ones, with the reason:

- **One address instead of two.** Hosted Podium serves the interface itself. Two addresses would have needed CORS, a
  second deployment and a second way to sign in, for nothing. Vercel only shows a page that says Podium is paused.
- **The package is called `podium-chat`**, because `podium` belongs to somebody else on PyPI. The command stays `podium`.
- **Some allowed tools ask all the same.** Once a chat holds texts from elsewhere, opening an unknown address and saving
  a memory need a yes. A text can give the model orders, and these two could carry words out or into every later chat.
- **Previews needed a second lock.** A content policy does not stop WebRTC, so a `Connection-Allowlist` closes it in
  Chrome and Edge. Other browsers do not know that header yet.
- **Memories are read out of finished chats only if you want it**, and web search is off until it is switched on. Both
  send words to somebody without being asked.
- **A skill or prompt instead of a persona**, as planned, and `/` offers both.

## 5. What the reviews found

Every part was built with its tests and then attacked by a reviewer who had not written it: nine for the backend, five
for the interface, two more for the gaps in the tests. They reported well over a hundred problems with a way to see each.
Nearly all are fixed, each with a test, and section 7 has what was left. A few examples, because they show where such an
app breaks:

- A page of 586 bytes, packed several times, froze all of Podium. So did a server that repeats a long request in its
  error, and a text with 50,000 spaces in a row.
- A chat that was opened again went on with another model than the one it showed.
- A message sent while its chat was still loading started a new branch without everything before it.
- A tool schema with `oneOf` at its root made Claude refuse every chat, and GPT-5.4 cannot use tools and a thinking
  level together on Chat Completions.
- After any dialog was closed in Chrome, the message box looked ready and swallowed everything that was typed.

## 6. Not proven

- **No real provider was asked.** The network here was closed and there were no keys. The adapters were written from the
  vendors' own specifications and SDKs and tested with their bytes. The same holds for Ollama, E2B, the search engines
  Tavily, Brave and Exa, Clerk, S3 and KMS.
- **No real export of ChatGPT or Claude was imported**, only files made after their published form.
- **Only Chromium on Linux was tried.** Firefox, Safari, Windows, macOS, phones and screen readers were not.
- The container was built and run with stand-ins for two of its base images. The Terraform files were only applied to a
  pretend AWS.
- The old database was not restored from its snapshot. The upgrade is tested with rows in the old schema.

## 7. Known and left

- Search finds whole words and beginnings, not words in the middle of Chinese or Japanese sentences.
- When two windows change the same prompt, memory or skill, the last one wins.
- Going back in the browser while a form of a prompt or skill is open drops its text.
- Two new chats in two windows share one draft. The mark for unread replies is kept for each window.
- A server that takes the request but never answers makes Stop wait until the connection is closed.
- Footnotes are shown as they are written, and a wide formula inside a line is cut off in a narrow window.
- In a chat of 10,000 messages the first message after a start takes up to 0.6 s, and other chats wait for that.
- Words of deleted chats leave the database file with the next clean-up, not at once.

Ideas that were left for later: dictation, a table view for CSV files, prompts and resources of MCP servers in the `/`
menu, and saying "treat this model like that one" for models nobody knows.

## 8. Blockers

None. There is no `podium-harness-blockers.md`.
