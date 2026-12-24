# Podium as a personal model harness: done

What was built from [podium-harness.md](podium-harness.md), what turned out differently, and what is not proven.
Finished on 2026-12-24.

## 1. What there is now

`podium` starts one process, opens the browser and talks to any model: 20 providers with a key, 5 runtimes on your own
computer, or any address that speaks one of five protocols. No account, no database server, no Docker, no OpenAI key.

| Area | Built |
|---|---|
| Models | Live lists with context, price and size. Model and thinking level per message, favourites, up to four models at once, a model for small jobs and one for search by meaning |
| Chat | Stop, continue, edit, try again with any model, every version kept, branches, waiting messages, drafts, quotes, dictation, screenshots, temporary chats. A reply goes on without the browser and is there when it comes back |
| Reading | Markdown while it is written, code, tables, maths, diagrams, thinking and tool steps, sources, reading aloud, a side panel with documents and safe previews |
| Knowledge | Projects, files (PDF, Office, EPUB, notebooks, pictures, any text or code) that open beside the chat, tables as tables, and go into the next chat from the plus menu, memories, prompts, skills, search in everything |
| Tools | Web search, reading pages, files, past chats, memories, making and changing pictures, Python in a sandbox that works on your files, and any MCP server (stdio and HTTP, with sign-in) |
| Other apps | Podium is an MCP server, by address and as `podium mcp` |
| Data | Import from ChatGPT and Claude, export, `podium backup` and `podium restore` |
| Interface | 29 modules, 19 of them with a switch, own modules from a folder, eight themes, own shortcuts, narrow windows, keyboard only |
| Hosted | The same code with Clerk, guests, Postgres, S3 and KMS, in one container |

## 2. Before and after

A provider that only pretends answers at once, so only Podium's own time counts. The machine runs up to four times
slower in some minutes than in others, because it is shared. So the old and the new Podium were measured in turns at the
end, four to six rounds each, and every number is the middle one.

| | Before | After | Goal |
|---|---|---|---|
| Until the provider gets the request, median | 31.5 ms | 16.6 ms | 15 ms |
| From the provider's first word to yours | 3.3 ms | 1.2 ms | 5 ms |
| From the last word until you can go on | 2,517 ms (default mode, with a critic that takes 2.5 s) | 6.6 ms | 50 ms |
| Frames a second, 2,000 tokens at 4 ms | 12.5 | 60.1 | 55 |
| Longest freeze while a reply is written | 4,347 ms | none above 50 ms | 50 ms |
| From a key to its letter meanwhile, 95 % | typing was locked | 18.5 ms | 33 ms |
| Newest of 500 messages can be read | not measured | 93 ms | 150 ms |
| Start until it answers | 3.7 s for the import alone, after Postgres and Redis | 1.0 s | 1 s |
| Memory after 30 quiet seconds | 273 MB after the import alone, and a second process | 109 MB | 120 MB |
| Until a stop reaches the provider | there was no stop | 2.1 ms | 100 ms |
| JavaScript of the first screen, packed | not measured | 149 kB | 150 kB |

One goal is met only while the machine has its full speed. The first line was 12.5 ms then, and 16.6 ms in the slow
minutes of the last evening. That is not from what was added since: an older version, measured in turns with this one,
took as long.

`uv run python -m scripts.measure` and `frontend/e2e/performance.spec.ts` repeat this.

## 3. The list from section 7 of the plan

| | Result | Shown by |
|---|---|---|
| 1 Starts within a second with nothing installed | yes, just: 0.85 s at full speed, 1.0 s in a slow minute | `scripts/measure.py`, `e2e/first-run.spec.ts` |
| 2 At most 15 ms and 5 ms | 12.5 ms and 1.0 ms at full speed, 16.6 ms and 1.2 ms in a slow minute | `scripts/measure.py` |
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
| 17 At most 150 kB for the first screen | yes, 149 kB | `npm run build` |
| 18 Tests need no key and no network | yes | CI |
| 19 Any model that calls tools can make a picture and change it | yes | `e2e/pictures.spec.ts` |
| 20 Spoken words land at the cursor, the recording is gone | yes | `e2e/dictation.spec.ts` |

**Tests:** 4,565 for the backend on SQLite and Postgres, 956 for the interface, 44 in a real browser. All pass, here and
in CI. Three more backend tests are skipped, because they say something about only one of the two databases.

## 4. What is different from the plan

Decisions that changed stand in the plan itself, marked "Changed". The bigger ones, with the reason:

- **One address instead of two.** Hosted Podium serves the interface itself. Two addresses would have needed CORS, a
  second deployment and a second way to sign in, for nothing. Vercel only shows a page that says Podium is paused.
- **The package is called `podium-chat`**, because `podium` belongs to somebody else on PyPI. The command stays
  `podium`.
- **Some allowed tools ask all the same.** Once a chat holds texts from elsewhere, opening an unknown address and saving
  a memory need a yes. A text can give the model orders, and these two could carry words out or into every later chat.
- **Previews needed a second lock.** A content policy does not stop WebRTC, so a `Connection-Allowlist` closes it in
  Chrome and Edge. Other browsers do not know that header yet.
- **Memories are read out of finished chats only if you want it**, and web search is off until it is switched on. Both
  send words to somebody without being asked.
- **A skill or prompt instead of a persona**, as planned, and `/` offers both.
- **More than planned.** Pictures, dictation, tables, screenshots, "Continue" under a reply that was cut off, files used
  again in other chats, Python that works on your files, and commands for the open chat. Somebody who comes from ChatGPT
  looks for these in the first week.

## 5. What the reviews found

Every part was built with its tests and then attacked by a reviewer who had not written it: nine for the backend, five
for the interface, two for the gaps in the tests, three for pictures, dictation and the way of somebody who comes from
ChatGPT, and two for what was added last. They reported well over a hundred problems with a way to see each. Nearly all
are fixed, each with a test, and section 7 has what was left. At the end somebody read only the documents and tried
every sentence: 43 did not hold. Where the program should have done what they promised, the program was changed. A few
examples show where such an app breaks:

- A page of 586 bytes, packed several times, froze all of Podium. So did a server that repeats a long request in its
  error, and a text with 50,000 spaces in a row.
- A chat that was opened again went on with another model than the one it showed.
- A message sent while its chat was still loading started a new branch without everything before it.
- A tool schema with `oneOf` at its root made Claude refuse every chat, and GPT-5.4 cannot use tools and a thinking
  level together on Chat Completions.
- After any dialog was closed in Chrome, the message box looked ready and swallowed everything that was typed.
- The microphone stayed on without a sign of it when somebody left the chat while the browser was still asking.
- Words that Python printed from a stranger's file did not count as foreign, so orders in them could have opened any
  address without a question.
- "Archive this chat" said that it worked in a temporary chat too, and a day later the chat was gone.
- Python never ran for anybody who followed the README, because its package was an extra that no document named.
- A picture that was paid for was lost when the provider's link to it had expired or led somewhere else.

## 6. Not proven

- **No paid model answered.** There were no keys, and the network here was closed to nearly every provider. The adapters
  were written from the vendors' own specifications and SDKs and are tested with their bytes. Google's server was asked
  with a made-up key: its addresses exist, and its refusal is understood.
- **Ollama and llama.cpp were real**, with a tiny model made for this that answers nonsense. All four protocols that
  they speak worked, with thinking, tools, stopping and search by meaning, also both of them side by side in one chat.
  LM Studio, vLLM and LiteLLM were not tried.
- **E2B, Tavily, Brave, Exa, Clerk, S3 and KMS were never asked.** What Podium sends them was compared with their
  packages and documents.
- **No real microphone and no real screen**, only the pretend ones of Chromium.
- **No real export of ChatGPT or Claude was imported**, only files made after their published form.
- **Only Chromium on Linux was tried.** Firefox, Safari, Windows, macOS, phones and screen readers were not.
- The container was built and run with stand-ins for two of its base images. The Terraform files were only applied to a
  pretend AWS.
- The old database was not restored from its snapshot. The upgrade, and the script that takes the chats out of it, are
  tested with rows in the old schema.

## 7. Known and left

- Search finds whole words and beginnings, not words in the middle of Chinese or Japanese sentences.
- When two windows change the same prompt, memory or skill, the last one wins.
- Going back in the browser while a form of a prompt or skill is open drops its text.
- Two new chats in two windows share one draft. The mark for unread replies is kept for each window.
- Footnotes are shown as they are written, and a wide formula inside a line is cut off in a narrow window.
- A picture that arrives slowly pushes the words below it down.
- OpenDocument spreadsheets open as text, not as tables.
- In a chat of 10,000 messages the first message after a start takes up to 0.6 s, and other chats wait for that.
- Words of deleted chats leave the database file with the next clean-up, not at once.

Ideas that were left for later: a research mode that works for minutes, a list of known tool servers to choose from,
changing a document by hand in the side panel, prompts and resources of MCP servers in the `/` menu, and saying "treat
this model like that one" for models nobody knows.

## 8. Blockers

None. There is no `podium-harness-blockers.md`.
