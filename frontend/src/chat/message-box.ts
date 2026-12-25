import { sentence } from '../api/client'
import { dataOf, knownData } from '../api/data'
import type { FilePart, UserPart } from '../api/types'
import { newId } from '../core/ids'
import type { Choice, Composer, ComposerState, OpenChat, Options, Piece } from '../core/module'
import { createStore, recall, remember, remembered, type Store } from '../core/store'
import { toast } from '../core/toasts'
import { bytes } from '../core/format'
import { dropFiles, fileAddress } from './files'
import { choiceOf, firstChoice, keyOf, lastChoice, offersOf, type Offer } from './models'

/** Stands for the id of a chat that has none yet. */
export const NEW = 'new'
/** Together with the id of a chat: its first message, which had not arrived when the window was closed. */
export const UNSENT = 'unsent.'
export const NO_OPTIONS: Options = { web: false, memory: true, off: [], params: {}, context_limit: null }
const LONGEST_NAME = 60
const DRAFT_MS = 200

interface Draft {
  text: string
  pieces: Piece[]
  at: number
}

/** The message box of one chat. The text lives in the text field itself, so typing draws nothing again. */
export class MessageBox implements Composer {
  readonly state: Store<ComposerState>
  #field: HTMLTextAreaElement | null = null
  #text: string
  #timer = 0
  #isSettled = false
  #isEarly = false
  #isClosed = false

  constructor(readonly chat: OpenChat) {
    if (this.#isNew) takeUnsent()
    const draft = recall<Draft>(this.#key)
    this.#text = draft?.text ?? ''
    const pieces = draft?.pieces ?? []
    this.state = createStore<ComposerState>({
      blank: !this.#text.trim() && !pieces.length,
      pieces,
      models: [],
      options: { ...NO_OPTIONS, web: recall('web') ?? false },
    })
  }

  /** Not the same as having no chat yet: one that is still loading has none either. */
  get #isNew(): boolean {
    return this.chat.state.get().phase === 'new'
  }

  /** New chats share a draft, those in a project another one: it is there again whenever a new chat is opened there. */
  get #key(): string {
    const { project_id } = this.chat.state.get().start
    return ['draft', ...(this.#isNew ? [NEW, project_id] : [this.chat.id])].filter(Boolean).join('.')
  }

  /** Takes over how the chat was set, once, and lets go of models that are not there any more. */
  settle(offers: Offer[]): void {
    const { chat, leaf, messages } = this.chat.state.get()
    if (!chat && !this.#isNew) return // what it was talked to with is not known yet
    if (!this.#isSettled) {
      this.#isSettled = true
      if (chat) this.state.set(now => ({ ...now, options: { ...now.options, ...(chat.settings.options as Partial<Options>) } }))
    }
    if (!offers.length) return
    const { models } = this.state.get()
    const known = new Set(offers.map(offer => offer.key))
    const left = models.filter(choice => known.has(keyOf(choice.model)))
    if (left.length && left.length === models.length) return
    const last = leaf ? messages.get(leaf) : undefined
    const first = (last && choiceOf(last, offers)) ?? firstChoice(offers, chat?.settings)
    this.state.set(now => ({ ...now, models: left.length ? left : first ? [first] : [] }))
  }

  // ---- the text ----

  /** The text field is there. Gives back what lets go of it. */
  mount(field: HTMLTextAreaElement): () => void {
    this.#field = field
    field.value = this.#text
    const keep = () => this.keep()
    window.addEventListener('pagehide', keep)
    return () => {
      window.removeEventListener('pagehide', keep)
      this.#text = field.value
      this.keep()
      this.#field = null
    }
  }

  /** The person leaves. What is still on its way to this box is not saved any more. */
  close(): void {
    this.keep()
    this.#isClosed = true
  }

  /** Saves what was typed a moment ago. Without any, the draft may be that of another window. */
  keep(): void {
    if (this.#timer) this.#save()
  }

  /** To be called after every change of the text field. */
  typed(): void {
    this.#text = this.#field?.value ?? this.#text
    this.#weigh()
    clearTimeout(this.#timer)
    this.#timer = window.setTimeout(() => this.#save(), DRAFT_MS)
  }

  text(): string {
    return this.#field?.value ?? this.#text
  }

  around(): [before: string, after: string] {
    const field = this.#field
    return field ? [field.value.slice(0, field.selectionStart), field.value.slice(field.selectionEnd)] : [this.#text, '']
  }

  /** What would be sent now. */
  parts(): UserPart[] {
    const pieces = this.state.get().pieces.flatMap(({ part }) => part ?? [])
    const text = this.text().trim()
    return text ? [...pieces, { type: 'text', text, step: 0 }] : pieces
  }

  write(text: string, where: 'cursor' | 'all' | [start: number, end: number] = 'cursor'): void {
    const field = this.#field
    if (Array.isArray(where)) this.#replace(text, ...where)
    else if (field) {
      field.focus()
      if (where === 'all') field.select()
      this.#type(text, field)
    } else {
      this.#text = where === 'all' ? text : this.#text + text
    }
    this.typed()
  }

  #replace(text: string, start: number, end: number): void {
    const field = this.#field
    if (!field) return void (this.#text = this.#text.slice(0, start) + text + this.#text.slice(end))
    const moved = (at: number) => (at < start ? at : Math.max(at, end) + text.length - (end - start))
    const cursor = [moved(field.selectionStart), moved(field.selectionEnd)] as const
    field.setSelectionRange(start, end)
    this.#type(text, field)
    field.setSelectionRange(...cursor)
  }

  /** In place of what is selected. */
  #type(text: string, field: HTMLTextAreaElement): void {
    // The old way of typing for someone is the only one that can be undone. It types into whatever has the focus.
    if (document.activeElement === field && document.execCommand?.(text ? 'insertText' : 'delete', false, text)) return
    field.setRangeText(text, field.selectionStart, field.selectionEnd, 'end')
    field.dispatchEvent(new Event('input', { bubbles: true }))
  }

  focus(): void {
    this.#field?.focus()
  }

  // ---- what goes along ----

  add(piece: Piece): void {
    this.state.set(now => ({ ...now, pieces: [...now.pieces.filter(({ id }) => id !== piece.id), piece] }))
    this.#changed()
  }

  update(id: string, changes: Partial<Piece>): void {
    this.state.set(now => ({ ...now, pieces: now.pieces.map(piece => (piece.id === id ? { ...piece, ...changes } : piece)) }))
    this.#changed()
  }

  remove(id: string): void {
    dropFiles(this.state.get().pieces.filter(piece => piece.id === id).map(({ part }) => part))
    this.state.set(now => ({ ...now, pieces: now.pieces.filter(piece => piece.id !== id) }))
    this.#changed()
  }

  // ---- who answers, and how ----

  choose(models: Choice[]): void {
    if (models[0]) lastChoice.set(models[0])
    this.state.set(now => ({ ...now, models }))
  }

  set(options: Partial<Options>): void {
    this.state.set(now => ({ ...now, options: { ...now.options, ...options } }))
    // A new chat begins the way the last new one was set.
    if (options.web !== undefined && this.#isNew) remember('web', options.web)
  }

  // ---- sending ----

  send(how: 'wait' | 'now' = 'wait'): void {
    const { pieces, models } = this.state.get()
    const parts = this.parts()
    if (!parts.length && !pieces.length) return
    const isLoading = this.chat.state.get().phase === 'loading' // then the message waits, and so does the model
    if (!models.length && !isLoading) return knownData('GET /connections') ? void toast('Choose a model first.', { bad: true }) : void this.#sendOnceKnown(how)
    if (pieces.some(piece => piece.problem)) return void toast('Remove what could not be added, then send again.', { bad: true })
    if (pieces.some(piece => !piece.part)) return void toast('Still on its way. Send again in a moment.')
    this.clear()
    this.chat.send(parts, how)
  }

  /** The window has only just opened, and Podium has not said yet which models there are. */
  async #sendOnceKnown(how: 'wait' | 'now'): Promise<void> {
    if (this.#isEarly) return
    this.#isEarly = true
    try {
      this.settle(offersOf(await dataOf('GET /connections')))
      this.send(how)
    } catch (error) {
      toast(sentence(error), { bad: true })
    }
    this.#isEarly = false
  }

  clear(): void {
    this.#text = ''
    if (this.#field) {
      this.#field.value = ''
      this.#field.dispatchEvent(new Event('input', { bubbles: true }))
    }
    this.state.set(now => ({ ...now, blank: true, pieces: [] }))
    this.#save()
  }

  /** Puts a message back that could not be sent. False when something else is in the box by now. */
  restore(parts: UserPart[]): boolean {
    if (!this.state.get().blank) return false
    this.state.set(now => ({ ...now, pieces: parts.filter(part => part.type !== 'text').map(pieceOf) }))
    this.write(parts.map(part => (part.type === 'text' ? part.text : '')).join(''), 'all')
    return true
  }

  #changed(): void {
    this.#weigh()
    this.#save()
  }

  #weigh(): void {
    const blank = !this.#text.trim() && !this.state.get().pieces.length
    this.state.set(now => (now.blank === blank ? now : { ...now, blank }))
  }

  #save(): void {
    clearTimeout(this.#timer)
    this.#timer = 0
    if (this.#isClosed) return
    // An upload cannot go on in another window, so only what is ready is kept.
    const pieces = this.state.get().pieces.filter(piece => piece.part)
    const text = this.text()
    remember(this.#key, text || pieces.length ? ({ text, pieces, at: Date.now() } satisfies Draft) : undefined)
  }
}

/** First messages that never arrived become part of the draft for new chats. */
function takeUnsent(): void {
  const names = remembered().filter(name => name.startsWith(UNSENT))
  if (!names.length) return
  const parts = names.flatMap(name => recall<UserPart[]>(name) ?? [])
  const draft = recall<Draft>(`draft.${NEW}`)
  const texts = [draft?.text, ...parts.map(part => part.type === 'text' && part.text)]
  const pieces = [...(draft?.pieces ?? []), ...parts.filter(part => part.type !== 'text').map(pieceOf)]
  remember(`draft.${NEW}`, { text: texts.filter(Boolean).join('\n\n'), pieces, at: Date.now() } satisfies Draft)
  for (const name of names) remember(name, undefined)
}

export function pieceOf(part: Exclude<UserPart, { type: 'text' }>): Piece {
  if (part.type === 'file') return filePiece(part)
  if (part.type === 'skill') return { id: `skill:${part.name}`, name: `/${part.name}`, note: 'Skill', part }
  const line = part.text.replace(/\s+/g, ' ')
  return { id: newId(), name: line.length > LONGEST_NAME ? `${line.slice(0, LONGEST_NAME)}…` : line, note: 'Quote', part }
}

export function filePiece(part: FilePart): Piece {
  return {
    id: part.file_id,
    name: part.name,
    note: bytes(part.size),
    part,
    picture: part.kind === 'image' ? fileAddress(part.file_id) : undefined,
    panel: { id: 'file', value: part.file_id },
  }
}
