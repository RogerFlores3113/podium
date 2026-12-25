import { ApiError, call, open, sentence } from '../api/client'
import { changed, setData } from '../api/data'
import type { ChatChanges, NewReply, NewRun } from '../api/schema'
import type { Chat, Decision, Message, UserPart } from '../api/types'
import { newId } from '../core/ids'
import type { ChatState, Choice, Editing, LiveRun, OpenChat, Waiting } from '../core/module'
import { takenAway } from '../core/registry'
import { createStore, recall, remember, type Store } from '../core/store'
import { tellTabs } from '../core/tabs'
import { toast } from '../core/toasts'
import { Smoother } from '../markdown/smooth'
import { readFrames, withMessages, withoutMessages, withPart, withText, type Frame, type Tree } from './frames'
import { MessageBox, UNSENT } from './message-box'
import { choiceOf, knownOffers, nameOf } from './models'
import { childrenOf, leafBelow } from './tree'

const FRESH_MS = 30_000
const RETRY_MS = [300, 700, 1500, 3000, 5000]

type Asked = Pick<Waiting, 'id' | 'parts'>
type Line = (signal: AbortSignal) => Promise<Response>

/** Is told what happens to a chat, whether it is on the page or not. */
export interface Watcher {
  /** Its first message goes out, so from now on it has an address. */
  first?(chat: LiveChat): void
  /** The first message could not be sent. It is a new chat again. */
  undone?(chat: LiveChat): void
  /** It is being answered. */
  began?(chat: LiveChat): void
  /** Every reply is there. */
  ended?(chat: LiveChat, replies: Message[]): void
}

/** One chat with its replies as they are written. It goes on when the page shows something else. */
export class LiveChat implements OpenChat {
  readonly state: Store<ChatState>
  readonly composer: MessageBox
  #shown = 0
  #loadedAt = 0
  #loading: Promise<void> | null = null
  #line: AbortController | null = null
  #smooth = new Map<string, { index: number; smoother: Smoother }>()
  #stopWanted = false
  /** How many messages went out. An answer that was asked for before the last one knows nothing of it. */
  #asks = 0
  /** On its way, and nobody has said yet that it arrived. */
  #unheard: { message: Waiting; isFirst: boolean } | null = null
  /** What waits only until the reply has stopped. */
  #urgent = new Set<string>()

  /** With `start` it is a new chat, without it one that the server knows. */
  constructor(
    readonly id: string,
    start?: ChatState['start'],
    private readonly watcher: Watcher = {},
  ) {
    this.state = createStore<ChatState>({
      id,
      chat: null,
      start: start ?? { project_id: null, temporary: false },
      messages: new Map(),
      children: new Map(),
      leaf: null,
      phase: start ? 'new' : 'loading',
      problem: null,
      run: null,
      waiting: (recall<Waiting[]>(`waiting.${id}`) ?? []).map(held),
      asked: null,
      editing: recall<Editing>(`editing.${id}`) ?? null,
    })
    remember(`editing.${id}`, undefined)
    this.composer = new MessageBox(this)
  }

  // ---- while it is on the page ----

  /** Someone looks at it. Gives back what to call when they stop. */
  attach(): () => void {
    this.#shown++
    if (this.state.get().phase !== 'new' && Date.now() - this.#loadedAt > FRESH_MS) void this.load()
    return () => {
      this.#shown--
      this.#leave()
    }
  }

  get isShown(): boolean {
    return this.#shown > 0
  }

  /** Something happened to it elsewhere. */
  refresh(): void {
    this.#loadedAt = 0
    if (this.#shown || this.state.get().waiting.some(message => !message.held)) void this.load()
  }

  /** Nothing would be lost if this were forgotten and loaded again later. */
  get isIdle(): boolean {
    const { run, waiting, editing } = this.state.get()
    return !this.#shown && !run && !waiting.length && !editing && !this.#loading
  }

  /** A browser allows few open connections, so only the chat on the page keeps one. The reply goes on without it. */
  #leave(): void {
    const { run } = this.state.get()
    if (this.#shown) return
    if (!run) this.state.set(now => ({ ...now, asked: null }))
    if (!run?.id) return
    this.#hangUp()
    this.#loadedAt = 0
    this.state.set(now => ({ ...now, run: null, asked: null }))
  }

  /** The window closes. What has not reached the server is there again the next time. */
  closing(): void {
    const { editing } = this.state.get()
    if (editing) remember(`editing.${this.id}`, editing)
    if (!this.#unheard) return
    const { message, isFirst } = this.#unheard
    const all = [message, ...this.state.get().waiting]
    if (!isFirst) return remember(`waiting.${this.id}`, all)
    // The server may not know this chat, and then its address leads nowhere.
    remember(`${UNSENT}${this.id}`, [...all.flatMap(({ parts }) => parts), ...this.composer.parts()])
  }

  // ---- loading ----

  load(): Promise<void> {
    return (this.#loading ??= this.#load().finally(() => (this.#loading = null)))
  }

  async #load(): Promise<void> {
    if (this.state.get().run && !this.state.get().run!.id) return // the server does not know the newest message yet
    const asks = this.#asks
    let answer
    try {
      answer = await call('GET /chats/{chat_id}', { chat_id: this.id })
    } catch (error) {
      const isGone = error instanceof ApiError && error.status === 404
      if (asks !== this.#asks) return
      if (isGone && this.#neverBegan()) return
      if (isGone || !this.state.get().chat) this.state.set(now => ({ ...now, phase: isGone ? 'gone' : 'failed', problem: sentence(error) }))
      return
    }
    if (asks !== this.#asks) return
    const { chat, messages, run_id } = answer
    if (!messages.length && this.#neverBegan()) return
    remember(`${UNSENT}${this.id}`, undefined)
    this.#loadedAt = Date.now()
    this.state.set(now => {
      const live = new Set(now.run?.replies)
      // Finished messages never change. Keeping them means that nothing is drawn again.
      const kept = messages.map(message => {
        const known = now.messages.get(message.id)
        return known && (live.has(message.id) || known.status !== 'running') ? known : message
      })
      return {
        ...now,
        chat,
        messages: new Map(kept.map(message => [message.id, message])),
        children: childrenOf(kept),
        leaf: chat.leaf_id ?? messages.at(-1)?.id ?? null,
        phase: 'ready',
        problem: now.phase === 'failed' ? null : now.problem,
      }
    })
    if (messages.some(({ id }) => this.state.get().waiting.some(message => message.id === id))) {
      this.#wait(now => now.filter(({ id }) => !messages.some(message => message.id === id))) // it did arrive
    }
    this.composer.settle(knownOffers())
    if (this.state.get().run) return
    if (run_id && this.#shown) void this.#follow(run_id)
    else if (!run_id) this.#sendNext()
  }

  /** The window was closed before its first message arrived. That one is in the box of the next new chat. */
  #neverBegan(): boolean {
    if (!recall(`${UNSENT}${this.id}`)) return false
    this.watcher.undone?.(this)
    return true
  }

  // ---- sending ----

  send(parts: UserPart[], how: 'wait' | 'now' = 'wait'): void {
    const message = { id: newId(), parts, held: false }
    if (this.#canAsk) return this.#continue(message)
    const { run } = this.state.get()
    if (how === 'wait' && !run?.stopping) return this.#wait(now => [...now, message])
    this.#urgent.add(message.id)
    const isUrgent = ({ id }: Waiting) => this.#urgent.has(id)
    this.#wait(now => [...now.filter(isUrgent), message, ...now.filter(other => !isUrgent(other))])
    if (!run?.stopping) this.stop()
  }

  /** Before the chat is there, nobody knows what a message follows. */
  get #canAsk(): boolean {
    const { run, phase } = this.state.get()
    return !run && phase !== 'loading'
  }

  #continue(message: Waiting): void {
    void this.#ask(this.state.get().leaf, message, this.composer.state.get().models)
  }

  again(reply: string, choices?: Choice[]): void {
    const message = this.state.get().messages.get(reply)
    if (!message?.parent_id || this.#isBusy()) return
    const same = choiceOf(message, knownOffers())
    void this.#ask(message.parent_id, null, choices ?? (same ? [same] : this.composer.state.get().models.slice(0, 1)))
  }

  /** Another branch cannot begin while this one is still being written. */
  #isBusy(): boolean {
    const isBusy = this.state.get().run !== null
    if (isBusy) toast('Wait until the reply is done, or stop it first.')
    return isBusy
  }

  startEditing(id: string | null): void {
    const message = this.state.get().messages.get(id ?? '')
    const parts = (message?.parts ?? []) as UserPart[]
    this.state.set(now => ({ ...now, editing: message ? { id: message.id, parts } : null }))
  }

  edit(id: string, parts: UserPart[]): void {
    const message = this.state.get().messages.get(id)
    if (!message || this.#isBusy()) return
    this.state.set(now => ({ ...now, editing: null }))
    void this.#ask(message.parent_id, { id: newId(), parts }, this.composer.state.get().models, id)
  }

  /** Shows everything at once, sends it, and follows the replies. The message keeps its id, so it can arrive only once. */
  async #ask(parent: string | null, asked: Asked | null, models: Choice[], edited?: string): Promise<void> {
    if (!models.length) return this.#refuse(asked, edited, 'Choose a model first.')
    const before = this.state.get()
    if (before.phase === 'new') this.watcher.first?.(this)
    this.#asks++
    const { project_id, temporary } = before.start
    const question = asked && { id: asked.id, parts: asked.parts }
    this.#unheard = question && { message: { ...question, held: true }, isFirst: before.phase === 'new' }
    const replies = models.map(({ model, effort }): NewReply => ({ id: newId(), model, effort }))
    const options = { ...this.composer.state.get().options }
    const gone = takenAway()
    const body: NewRun = {
      chat_id: this.id,
      chat: { project_id, temporary },
      parent_id: parent,
      message: question,
      replies,
      options: { ...options, ...gone, off: [...options.off, ...gone.off] },
      time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    }
    const at = new Date().toISOString() // the same for all: these replies were asked for together
    const added = [...(question ? [asQuestion(question.id, parent, question.parts, at)] : []), ...replies.map(reply => asReply(reply, question?.id ?? parent, at))]
    this.state.set(now => ({
      ...now,
      ...withMessages(now, added),
      chat: now.chat ?? asChat(this.id, now.start, question?.parts ?? []),
      leaf: replies[0]!.id,
      phase: 'ready',
      problem: null,
      asked: question?.id ?? parent,
      run: { id: null, replies: replies.map(reply => reply.id), lost: false, stopping: false },
    }))
    this.#listFirst()
    try {
      const heard = await this.#watch(signal => open('POST /runs', { body, signal }))
      if (heard) return
      this.#takeBack(before, added)
      this.#refuse(question, edited, null) // stopped before anything arrived
    } catch (error) {
      const kind = error instanceof ApiError ? error.kind : ''
      if (kind === 'already_sent') {
        this.#stopWanted = false
        this.#unheard = null
        return void this.#reload()
      }
      this.#takeBack(before, added)
      if (kind === 'busy' && question && !edited) {
        // Another window was faster. The message waits its turn.
        this.#wait(now => [{ ...question, held: false }, ...now])
        return void this.load()
      }
      this.#refuse(question, edited, sentence(error))
    }
  }

  #takeBack(before: ChatState, added: Message[]): void {
    const { chat, leaf, phase, asked } = before
    this.state.set(now => ({ ...now, ...withoutMessages(now, added.map(({ id }) => id)), chat, leaf, phase, asked, run: null }))
    this.#stopWanted = false
    this.#unheard = null
    changed('/chats')
    if (phase === 'new') this.watcher.undone?.(this)
  }

  /** What was written goes back to where it was written. */
  #refuse(asked: Asked | null, edited: string | undefined, problem: string | null): void {
    this.state.set(now => ({ ...now, problem }))
    if (!asked) return
    const { id, parts } = asked
    if (edited) this.state.set(now => ({ ...now, editing: { id: edited, parts } }))
    else if (!this.composer.restore(parts)) this.#wait(now => [{ id, parts, held: true }, ...now])
  }

  // ---- following the replies ----

  async #follow(id: string): Promise<void> {
    const writing = [...this.state.get().messages.values()].filter(message => message.status === 'running')
    this.state.set(now => ({ ...now, run: { id, replies: writing.map(message => message.id), lost: false, stopping: false } }))
    try {
      await this.#watch(signal => open('GET /runs/{run_id}/events', { run_id: id, signal }))
    } catch {
      await this.#reload()
    }
  }

  /** The run is over and nobody can say more about it. The chat has the result. */
  async #reload(): Promise<void> {
    this.#hangUp()
    this.state.set(now => ({ ...now, run: null }))
    await this.#loading
    await this.load()
  }

  /** Reads until everything is said, and connects again when the line breaks. False when nothing came at all. */
  async #watch(connect: Line): Promise<boolean> {
    this.#hangUp()
    const line = (this.#line = new AbortController())
    let heard = false
    for (let tries = 0; !line.signal.aborted; tries++) {
      try {
        for await (const frame of readFrames(await connect(line.signal))) {
          if (line.signal.aborted) return heard
          heard = true
          tries = 0
          this.#take(frame)
          if (frame.type === 'end') return true
        }
      } catch (error) {
        if (line.signal.aborted) return heard
        if (!isLost(error)) {
          if (!heard) throw error
          await this.#reload()
          return true
        }
      }
      const { run } = this.state.get()
      if (!run) return heard // only the title was missing
      this.#changeRun({ lost: true })
      const { id } = run
      if (id) connect = signal => open('GET /runs/{run_id}/events', { run_id: id, signal })
      await pause(RETRY_MS[Math.min(tries, RETRY_MS.length - 1)]!, line.signal)
    }
    return heard
  }

  #take(frame: Frame): void {
    if (frame.type === 'text') return this.#write(frame.id, frame.index, frame.text)
    if (frame.type === 'snapshot') {
      const isNew = this.state.get().run?.id === null
      this.#unheard = null
      this.#flush()
      this.#change(now => withMessages(now, frame.messages))
      if (frame.title !== null) this.#rename(frame.title)
      this.#changeRun({ id: frame.run_id, lost: false })
      this.watcher.began?.(this)
      if (isNew) tellTabs({ asked: this.id })
      if (this.#stopWanted) this.stop()
      this.#settle()
      this.#leave()
    } else if (frame.type === 'part') {
      this.#flush(frame.id)
      this.#change(now => withPart(now, frame.id, frame.index, frame.part))
    } else if (frame.type === 'message') {
      this.#flush(frame.message.id)
      this.#change(now => withMessages(now, [frame.message]))
      this.#settle()
    } else if (frame.type === 'title') {
      this.#rename(frame.title)
      this.#tellAll()
    }
  }

  #write(id: string, index: number, text: string): void {
    let writer = this.#smooth.get(id)
    if (writer?.index !== index) {
      writer?.smoother.flush()
      writer = { index, smoother: new Smoother(piece => this.#change(now => withText(now, id, index, piece))) }
      this.#smooth.set(id, writer)
    }
    writer.smoother.push(text)
  }

  /** Shows text that is held back for an even pace. */
  #flush(id?: string): void {
    for (const [message, { smoother }] of this.#smooth) if (!id || id === message) smoother.flush()
  }

  /** Once every reply is there, the next message can go, even while the chat still gets its name. */
  #settle(): void {
    const { run, messages } = this.state.get()
    if (!run) return
    const replies = run.replies.map(id => messages.get(id)).filter(message => message !== undefined)
    if (replies.some(message => message.status === 'running')) return
    this.#smooth.clear()
    this.#stopWanted = false
    this.#loadedAt = Date.now()
    this.state.set(now => ({ ...now, run: null }))
    this.#tellAll()
    this.watcher.ended?.(this, replies)
    if (replies.some(message => message.status !== 'complete')) this.#wait(now => now.map(message => (this.#urgent.has(message.id) ? message : held(message))))
    this.#sendNext()
  }

  #hangUp(): void {
    this.#line?.abort()
    this.#line = null
    this.#flush()
    this.#smooth.clear()
  }

  // ---- what waits ----

  #sendNext(): void {
    const waiting = this.state.get().waiting.find(message => !message.held)
    if (waiting) this.sendWaiting(waiting.id)
  }

  sendWaiting(id: string): void {
    if (!this.#canAsk) return this.#wait(now => now.map(message => (message.id === id ? { ...message, held: false } : message)))
    const message = this.dropWaiting(id)
    if (message) this.#continue(message)
  }

  dropWaiting(id: string): Waiting | undefined {
    const message = this.state.get().waiting.find(waiting => waiting.id === id)
    this.#urgent.delete(id)
    this.#wait(now => now.filter(waiting => waiting.id !== id))
    return message
  }

  #wait(change: (now: Waiting[]) => Waiting[]): void {
    this.state.set(now => ({ ...now, waiting: change(now.waiting) }))
    const { waiting } = this.state.get()
    remember(`waiting.${this.id}`, waiting.length ? waiting : undefined)
  }

  // ---- steering ----

  stop(): void {
    const { run } = this.state.get()
    if (!run) return
    this.#changeRun({ stopping: true })
    if (!run.id) {
      this.#stopWanted = true
      if (run.lost) this.#line?.abort() // nobody is there to hear it
      return
    }
    call('POST /runs/{run_id}/stop', { run_id: run.id }).catch(error => {
      if (error instanceof ApiError && error.status === 404) return this.#reload()
      this.#changeRun({ stopping: false })
      toast(sentence(error), { bad: true })
      return
    })
  }

  async answer(message: string, index: number, decision: Decision): Promise<void> {
    const { run } = this.state.get()
    if (!run?.id) return
    try {
      await call('POST /runs/{run_id}/answer', { run_id: run.id, body: { message_id: message, index, decision } })
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) return this.#reload()
      toast(sentence(error), { bad: true })
    }
  }

  show(message: string): void {
    const leaf = leafBelow(this.state.get().children, message)
    if (leaf === this.state.get().leaf) return
    this.state.set(now => ({ ...now, leaf, editing: null }))
    const { chat, run } = this.state.get()
    if (chat && (!run || run.id)) void this.change({ leaf_id: leaf }) // before that the server does not know the message
  }

  async change(changes: ChatChanges): Promise<void> {
    const { chat } = this.state.get()
    if (!chat) {
      const { project_id, temporary } = changes
      this.state.set(now => ({
        ...now,
        start: { project_id: project_id === undefined ? now.start.project_id : project_id, temporary: temporary ?? now.start.temporary },
      }))
      return
    }
    const { pinned, archived, settings, ...plain } = changes
    const shown: Chat = { ...chat, ...(plain as Partial<Chat>), settings: { ...chat.settings, ...settings } }
    if (pinned !== undefined) shown.pinned_at = pinned ? new Date().toISOString() : null
    if (archived !== undefined) shown.archived_at = archived ? new Date().toISOString() : null
    this.state.set(now => ({ ...now, chat: shown }))
    try {
      const saved = await call('PATCH /chats/{chat_id}', { chat_id: this.id, body: changes })
      this.state.set(now => ({ ...now, chat: now.chat === shown ? saved : now.chat }))
      if (!('leaf_id' in changes)) this.#tellAll()
    } catch (error) {
      this.state.set(now => ({ ...now, chat: now.chat === shown ? chat : now.chat }))
      toast(sentence(error), { bad: true })
    }
  }

  // ---- small helpers ----

  /** The list shows it, and other windows may have it open. */
  #tellAll(): void {
    changed('/chats')
    tellTabs({ chat: this.id })
  }

  #change(change: (now: Tree) => Tree): void {
    this.state.set(now => {
      const next = change(now)
      return next.messages === now.messages ? now : { ...now, ...next }
    })
  }

  #changeRun(changes: Partial<LiveRun>): void {
    this.state.set(now => ({ ...now, run: now.run && { ...now.run, ...changes } }))
  }

  #rename(title: string): void {
    this.state.set(now => ({ ...now, chat: now.chat && { ...now.chat, title } }))
  }

  /** The list of chats shows it on top at once. */
  #listFirst(): void {
    const chat = { ...this.state.get().chat!, updated_at: new Date().toISOString() }
    if (chat.temporary) return
    setData('GET /chats', undefined, now => {
      if (now.pinned.some(({ id }) => id === chat.id)) return now
      return { ...now, chats: [chat, ...now.chats.filter(({ id }) => id !== chat.id)] }
    })
  }
}

const held = (message: Waiting): Waiting => ({ ...message, held: true })

/** Podium cannot be reached right now. Everything else is an answer. */
function isLost(error: unknown): boolean {
  return error instanceof ApiError && (error.kind === 'offline' || error.kind === 'closing' || [502, 503, 504].includes(error.status))
}

async function pause(ms: number, signal: AbortSignal): Promise<void> {
  await new Promise<void>(resolve => {
    const timer = setTimeout(resolve, ms)
    const now = () => {
      clearTimeout(timer)
      resolve()
    }
    signal.addEventListener('abort', now, { once: true })
    window.addEventListener('online', now, { once: true, signal })
  })
}

// ---- how things look before the server has answered ----

function asQuestion(id: string, parent: string | null, parts: UserPart[], at: string): Message {
  return { id, parent_id: parent, role: 'user', status: 'complete', parts, model: null, usage: null, error: null, created_at: at, finished_at: at }
}

function asReply({ id, model, effort = null }: NewReply, parent: string | null, at: string): Message {
  const offer = knownOffers().find(({ ref }) => ref.connection_id === model.connection_id && ref.model_id === model.model_id)
  const used = {
    connection_id: model.connection_id,
    connection: offer?.connection.name ?? '',
    id: model.model_id,
    name: offer ? nameOf(offer.info) : model.model_id,
    effort,
  }
  return { ...asQuestion(id, parent, [], at), role: 'assistant', status: 'running', model: used, finished_at: null }
}

function asChat(id: string, start: ChatState['start'], parts: UserPart[]): Chat {
  const now = new Date().toISOString()
  const words = parts.map(part => (part.type === 'text' ? part.text : part.type === 'file' ? part.name : '')).find(Boolean) ?? ''
  const title = words.trim().split('\n')[0]!.slice(0, 60)
  return { id, title, ...start, settings: {}, leaf_id: null, pinned_at: null, archived_at: null, created_at: now, updated_at: now }
}
