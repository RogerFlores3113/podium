# Your own modules

Podium's interface is a list of modules. Everything in it is one, also the chat list, search and voice, and you can
switch most of them off in Settings, Modules. A file in your own folder adds one more. There is nothing to build.

## Start

1. Open Settings, Modules. Under "Your own" stands the folder, for example
   `~/.local/share/podium/modules`. Make it if it is not there yet.
2. Put a file into it, for example [`word-count.js`](examples/word-count.js) from this repository.
3. Reload Podium, open the page again, and switch the file on.

Nothing in a file runs before you switch it on. From then on it can do in Podium whatever you can: read your chats,
ask your models, change your settings. Look at a file from somebody else before you switch it on.

After you change a file, reload Podium. What goes wrong is written beside its switch, and with more detail in the
console of the browser. Only a mistake in a click, a key or a timer of your own stands nowhere but there. A hosted
Podium has no such folder.

## What a file looks like

```js
export default ({ h, toast }) => ({
  name: 'Hello',
  about: 'Says hello.',
  fills: {
    command: [{ id: 'hello', name: 'Say hello', keys: 'mod+shift+h', run: () => toast('Hello!') }],
  },
})
```

It exports a function. The function gets everything Podium hands out and gives back the module: a `name`, one sentence
`about` it, and what it `fills`. With `start` it can also do work of its own:

```js
start() {
  const timer = setInterval(look, 60_000)
  return () => clearInterval(timer) // when it is switched off
},
```

The file has to stand for itself. It cannot import another file, and it gets nothing from the internet: no code, no
data, no pictures.

## Places to fill

Each place takes a list. What an entry needs is written in
[`frontend/src/core/module.ts`](../frontend/src/core/module.ts), which is the same contract that Podium's own modules
keep to. `view` is always a React component.

| Place | What it adds |
| --- | --- |
| `command` | Something to do, in the search window (⌘K), with keys if you like |
| `sidebarRow`, `sidebarPart` | A row at the top of the sidebar, or a part under it |
| `page` | A page with an address: `{ path: '/plants/:id', view }` |
| `settingsPage`, `settingsPart` | A page in Settings, or lines on one that is there |
| `panel` | Something for the side panel. Open it with `openPanel(id, value)` |
| `overlay` | Always there, for dialogs |
| `theme` | A set of colours |
| `finder` | More things for the search window to find |
| `chatHeader`, `chatAction` | Beside the title of a chat, or in its menu |
| `messageAction`, `messageNote` | A button or a menu line under a message, or quiet words after them |
| `part`, `toolView` | How a kind of piece, or the steps of a tool, are drawn |
| `code`, `codeAction` | Draws code of a language, or adds a button to code blocks |
| `composerButton`, `composerPart`, `addMenu` | In, above, or in the plus menu of the message box |
| `chatSwitch` | A switch in the menu of what a chat may use |
| `intake` | Takes what is pasted or dropped |
| `slash` | More things that `/` offers |
| `turn`, `firstRun`, `projectPart` | Another way to show replies, the first screen, a project's page |
| `fileAction`, `pictureAction` | A line in the menu of a file, or a button on a picture |

A theme names the colours it changes and takes the others from Podium's light or dark one. The names are in
[`frontend/src/ui/themes.css`](../frontend/src/ui/themes.css).

```js
export default () => ({
  name: 'Plum',
  about: 'A dark theme in purple.',
  fills: {
    theme: [
      {
        id: 'plum',
        name: 'Plum',
        dark: true,
        tokens: {
          '--bg': '#1c1420',
          '--side': '#170f1b',
          '--surface': '#261b2b',
          '--surface-2': '#322539',
          '--line': '#40304a',
          '--accent': '#d9a3e8',
        },
      },
    ],
  },
})
```

## What the function gets

| Name | What it is |
| --- | --- |
| `React`, `h` | React, and `React.createElement` under a short name |
| `ui` | Podium's own parts: `Button`, `IconButton`, `CopyButton`, `MenuButton`, `Dialog`, `Icon`, `Link`, `Page`, `Section`, `Rows`, `Row`, `Nothing`, `Problem`, `TextField`, `KeptField`, `SelectField`, `Segments`, `Switch` |
| `toast(text)`, `confirm({ title, text, action })`, `askFor({ title, label, action })` | Says something, asks for a yes, asks for a line of text |
| `navigate(path)`, `openPanel(id, value)`, `closePanel()`, `copyText(text)` | What their names say |
| `chat()` | The chat on the page, or null. `chat().state.get().messages` are its messages, `chat().composer.write(text, 'cursor')` writes into the message box, `chat().send([{ type: 'text', text }])` sends |
| `call(route, args)`, `useData(route, args)`, `changed(path)`, `sentence(error)` | Podium's API: asks once, asks and keeps the answer in a component, makes everyone who shows it ask again, and turns what went wrong into a sentence. The routes are in `/api/openapi.json`, for example `call('GET /prompts')` |
| `useUi(name, fallback)` | A value in your settings, like `useState`. Begin the name with that of your module |
| `createStore(value)`, `createKept(name, value)`, `useStore(store)` | A value for as long as the window is open, one that this browser remembers, and how a component reads them |

These names stay. Tools for the model are not made here: they come from
[MCP servers](https://modelcontextprotocol.io), which you add in Settings, Tools.
