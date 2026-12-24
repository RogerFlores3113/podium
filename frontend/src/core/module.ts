// What a feature can add to Podium. This file is the contract: the shell knows only these places,
// and every feature, the chat's own included, is a module that puts something into them.
import type { ComponentType } from 'react'
import type { ChatChanges, FileOut } from '../api/schema'
import type { Chat, Decision, Me, Message, ModelRef, Part, Project, RunOptions, ToolPart, UserPart } from '../api/types'
import type { IconName } from '../ui/icon'
import type { Store } from './store'

export interface Module {
  /** Short and stable. It is what the switch in Settings is remembered by. */
  id: string
  /** As people read it in Settings. */
  name: string
  /** One plain sentence about what it does. */
  about: string
  /** Podium does not work without it, so it has no switch. */
  fixed?: boolean
  /** Not offered where it cannot work, for example programs on a hosted Podium. */
  works?(me: Me): boolean
  /** Tools of the server that belong to it. Switched off with it, so the model does not see them either. */
  tools?: string[]
  /** What is sent with every message while it is switched off. */
  whenOff?: { web?: false; memory?: false }
  /** Everything it adds. Switching the module off takes all of it away. */
  fills: { [Place in keyof Slots]?: Slots[Place][] }
  /** Work outside of the slots. Gives back what ends it. */
  start?(): () => void
}

/** Lower numbers come first. Without one, 100. */
interface Ordered {
  id: string
  order?: number
}

export interface Slots {
  // ---- the window ----

  /** A row at the top of the sidebar: a page to go to, or a command to run. */
  sidebarRow: Ordered & { name: string } & ({ to: string } | { command: string })
  /** A part of the sidebar under the rows, for example the list of chats. */
  sidebarPart: Ordered & { view: ComponentType }
  /** A page with an address. `path` can hold names: `/projects/:id`. */
  page: { path: string; view: ComponentType<{ params: Record<string, string> }> }
  /** A page in Settings. `words` helps to find it by search. */
  settingsPage: Ordered & { name: string; words?: string; view: ComponentType }
  /** Lines on a settings page of another module, where that page has room for them: `general`, `appearance`, `tools`. */
  settingsPart: Ordered & { page: string; view: ComponentType }
  /** Always there, whatever page is open. For dialogs. */
  overlay: { id: string; view: ComponentType }
  /** What the panel beside the chat can show. Opened with openPanel(id, value). */
  panel: { id: string; view: ComponentType<{ value: unknown }> }
  /** Something to do, with or without keys. All of them are listed in the search window. */
  command: Command
  /** A set of colours. */
  theme: Theme
  /** A section on the page of a project, between its instructions and its chats. */
  projectPart: Ordered & { view: ComponentType<{ project: Project }> }
  /** In the menu of a file, on the page of all files and on that of a project. */
  fileAction: Ordered & { name: string; run(file: FileOut): void }
  /** Things the search window finds, next to chats and commands. */
  finder: Ordered & { name: string; find(text: string): Found[] | Promise<Found[]> }

  // ---- a chat ----

  /** At the right end of the bar above the chat. */
  chatHeader: Ordered & { view: ComponentType<{ chat: OpenChat }> }
  /** In the menu of a chat. With `many`, also for several selected chats. */
  chatAction: Ordered & {
    name: string | ((chats: Chat[]) => string)
    many?: boolean
    danger?: boolean
    when?(chats: Chat[]): boolean
    run(chats: Chat[]): void
  }
  /** Replies shown in another way than one after the other. The first that fits is used. */
  turn: Ordered & { when(turn: Turn): boolean; view: ComponentType<{ turn: Turn }> }
  /** Shown in a new chat as long as there is no model to talk to. */
  firstRun: Ordered & { view: ComponentType }

  // ---- a message ----

  /** A button under a message, or a line in its menu. */
  messageAction: Ordered & {
    name: string
    /** With an icon it is a button in the row, without one a line in the menu. */
    icon?: IconName
    on: 'question' | 'reply' | 'both'
    when?(message: Message, chat: OpenChat): boolean
    /** Gives back true when a tick should show for a moment that it worked. */
    run(message: Message, chat: OpenChat, anchor: HTMLElement): unknown
  }
  /** Quiet words after the buttons of a reply. */
  messageNote: Ordered & { view: ComponentType<{ message: Message }> }
  /** How one kind of piece is drawn: files, quotes, sources. */
  part: { type: Part['type']; view: ComponentType<{ part: Part; message: Message }> }
  /** A button on a picture, in a chat and in the panel beside it. */
  pictureAction: Ordered & {
    name: string
    icon: IconName
    when?(): boolean
    /** Gives back true when a tick should show for a moment that it worked. */
    run(picture: Picture): unknown
  }
  /** How the steps of certain tools read. Without one, the tool's own title and its raw input and output. */
  toolView: {
    tools: string[]
    /** One line, for example "Searched the web" and "asyncio back-pressure". */
    line(part: ToolPart): { title: string; note?: string }
    view?: ComponentType<{ part: ToolPart }>
  }
  /** Draws code of some languages, for example a diagram. When it fails, the code is shown. */
  code: { languages: string[]; view: ComponentType<{ code: Code }> }
  /** A button on a code block. With `words` its name stands on it. */
  codeAction: Ordered & { name: string; icon: IconName; words?: boolean; when?(code: Code): boolean; run(code: Code): unknown }

  // ---- the message box ----

  composerButton: Ordered & { side: 'left' | 'right'; view: ComponentType<{ composer: Composer }> }
  /** Above the text: attachments, messages that wait, a tool that asks. */
  composerPart: Ordered & { view: ComponentType<{ composer: Composer }> }
  /** A line in the menu behind the plus. With `when`, only as long as it answers true. */
  addMenu: Ordered & { name: string; icon?: IconName; when?(): boolean; run(composer: Composer): void }
  /** A switch in the menu of what this chat may use. */
  chatSwitch: Ordered & { view: ComponentType<{ composer: Composer }> }
  /** Takes what is pasted or dropped. The first that answers true keeps it. */
  intake: Ordered & { take(data: DataTransfer, composer: Composer): boolean }
  /** What `/` at the start of a message offers. */
  slash: Ordered & { name: string; find(text: string): SlashItem[] | Promise<SlashItem[]> }
}

export interface Command {
  id: string
  name: string
  /** For example "mod+shift+o". People can choose others in Settings. */
  keys?: string | string[]
  /** Cannot be used right now. Its keys do what the browser does with them. */
  when?(): boolean
  /** Left out of the search window, for example "Search" itself. */
  hidden?: boolean
  run(): void
}

export interface Theme {
  id: string
  name: string
  dark: boolean
  /** Values for the tokens in ui/tokens.css, for example `{ '--accent': '#1f6fb2' }`. Themes that ship with Podium are in CSS. */
  tokens?: Record<`--${string}`, string>
}

export interface Found {
  id: string
  name: string
  note?: string
  run(): void
}

export interface SlashItem {
  id: string
  name: string
  note?: string
  run(composer: Composer): void
}

/** A picture that Podium has as a file. */
export interface Picture {
  id: string
  name: string
  /** Not known of one in a message, which belongs to the chat on the page. */
  file?: FileOut
}

export interface Code {
  text: string
  language: string
  /** Still being written. */
  open: boolean
}

/** A message of the person with all the replies there are to it, by id. The messages are in the chat's state. */
export interface Turn {
  chat: OpenChat
  question: string
  replies: readonly string[]
}

/** A model together with how long it should think. Null leaves that to the model. */
export interface Choice {
  model: ModelRef
  effort: string | null
}

export interface ChatState {
  id: string
  /** Null until the first message is on its way. */
  chat: Chat | null
  /** What a new chat will begin with. */
  start: { project_id: string | null; temporary: boolean }
  /** Every message of every branch, oldest first. */
  messages: ReadonlyMap<string, Message>
  /** Ids by parent. The first messages are under ''. */
  children: ReadonlyMap<string, readonly string[]>
  /** The last message of the branch that is shown. */
  leaf: string | null
  phase: 'new' | 'loading' | 'ready' | 'gone' | 'failed'
  problem: string | null
  run: LiveRun | null
  /** Messages that wait until the reply is done. */
  waiting: Waiting[]
  /** The message sent last from this window. The transcript goes there. */
  asked: string | null
  /** A message of the person that is being changed. */
  editing: Editing | null
}

export interface Editing {
  id: string
  parts: UserPart[]
}

export interface LiveRun {
  /** Null until the server answered. */
  id: string | null
  replies: string[]
  /** The connection was lost and is being set up again. */
  lost: boolean
  stopping: boolean
}

export interface Waiting {
  id: string
  parts: UserPart[]
  /** Loaded from an earlier visit. It is not sent before the person says so. */
  held: boolean
}

/** One chat, with everything that can be done to it. */
export interface OpenChat {
  readonly id: string
  readonly state: Store<ChatState>
  readonly composer: Composer
  /** Continue the chat. While a reply is being written, the message waits, or stops the reply with `now`. */
  send(parts: UserPart[], how?: 'wait' | 'now'): void
  /** Another version of a reply, from the same model or another one. */
  again(reply: string, choices?: Choice[]): void
  /** Open a message of the person for changes, or with null leave it as it is. */
  startEditing(message: string | null): void
  /** Another version of a message of the person, with new replies. */
  edit(message: string, parts: UserPart[]): void
  /** Show the branch with this message. */
  show(message: string): void
  stop(): void
  /** Allow or decline what a tool wants to do. `index` is the place of the tool part in the message. */
  answer(message: string, index: number, decision: Decision): Promise<void>
  change(changes: ChatChanges): Promise<void>
  sendWaiting(id: string): void
  dropWaiting(id: string): Waiting | undefined
}

/** Something that goes along with the text: a file, a quote, a skill. */
export interface Piece {
  id: string
  name: string
  note?: string
  /** What is sent. Null while it is not ready, for example during an upload. */
  part: UserPart | null
  /** Why it cannot be sent. */
  problem?: string
  /** 0 to 1 while it is on its way. */
  progress?: number
  /** The address of a small picture. */
  picture?: string
  /** What the panel shows when it is clicked. */
  panel?: { id: string; value: unknown }
}

export type Options = Required<Omit<RunOptions, 'context_limit'>> & { context_limit: number | null }

export interface ComposerState {
  /** Nothing is typed and nothing is attached. */
  blank: boolean
  pieces: Piece[]
  /** One model, or several to compare. Empty while there is none. */
  models: Choice[]
  options: Options
}

/** The message box of one chat. */
export interface Composer {
  readonly chat: OpenChat
  readonly state: Store<ComposerState>
  text(): string
  /** The text before and after the cursor, without what is selected. */
  around(): [before: string, after: string]
  /** Put text where the cursor is, in place of everything, or in place of a piece. Then the focus and the cursor stay where the person is typing. */
  write(text: string, where?: 'cursor' | 'all' | [start: number, end: number]): void
  focus(): void
  add(piece: Piece): void
  update(id: string, changes: Partial<Piece>): void
  /** The person takes it out. A file that no message shows is deleted with it. */
  remove(id: string): void
  /** Puts a whole message back, to change it. False when something else is in the box. */
  restore(parts: UserPart[]): boolean
  choose(models: Choice[]): void
  set(options: Partial<Options>): void
  send(how?: 'wait' | 'now'): void
}
