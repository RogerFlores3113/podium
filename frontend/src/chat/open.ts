// The chats that are open in this window, and which chats are being answered at all.
import { call } from '../api/client'
import { changed } from '../api/data'
import type { Message } from '../api/types'
import { newId } from '../core/ids'
import { createOwn, me } from '../core/me'
import type { ChatState, OpenChat } from '../core/module'
import { navigate } from '../core/router'
import { createKept, remember, remembered } from '../core/store'
import { onNews } from '../core/tabs'
import { LiveChat } from './live-chat'
import { NEW } from './message-box'

const KEPT = 12
const LOOK_MS = 2500
/** What this browser remembers of single chats, by the first part of its name. */
const OF_CHATS = ['draft', 'waiting', 'unsent', 'editing']

const open = new Map<string, LiveChat>()
me.subscribe(() => {
  if (me.get()) return
  for (const { composer } of open.values()) composer.close() // now, and not after everything else was cleared
  open.clear() // the next person must not find them
  held.clear()
})

export function chatOf(id: string): LiveChat {
  const chat = open.get(id) ?? new LiveChat(id, undefined, watcher)
  return keep(chat)
}

/** A chat without messages. The same one is given until its first message is sent, so nothing typed gets lost. */
export function freshChat(start: ChatState['start'] = { project_id: null, temporary: false }): LiveChat {
  for (const chat of open.values()) {
    const now = chat.state.get()
    if (now.phase === 'new' && now.start.project_id === start.project_id) return keep(chat)
  }
  return keep(new LiveChat(newId(), start, watcher))
}

/** Loaded ahead of time, for example when the mouse is on its row. */
export function preload(id: string): void {
  const chat = chatOf(id)
  if (chat.state.get().phase === 'loading') void chat.load()
}

/** The chat with this id, if it was opened in this window. */
export const openChat = (id: string): LiveChat | undefined => open.get(id)

/** They were deleted, so nothing of them stays in this browser. Without ids, all chats. */
export function forgetChats(ids?: string[]): void {
  const isGone = (id: string) => ids?.includes(id) ?? id !== NEW
  for (const chat of open.values()) if (chat.state.get().phase !== 'new' && isGone(chat.id)) open.delete(chat.id)
  for (const name of remembered()) {
    const [kind, id] = name.split('.') as [string, string | undefined]
    if (OF_CHATS.includes(kind) && id && isGone(id)) remember(name, undefined)
  }
  unseen.set(now => now.filter(id => !isGone(id)))
  answering.set(now => new Map([...now].filter(([id]) => !isGone(id)))) // no news of them any more
}

/** The chat that is on the page. */
export const current = createOwn<LiveChat | null>(null)

export const addressOf = (id: string): string => `/c/${id}`

const held = new Set<OpenChat>()

/** It stays open although nobody looks at it, until the returned function is called: something is still on its way into its message box. */
export function hold(chat: OpenChat): () => void {
  held.add(chat)
  return () => void held.delete(chat)
}

function keep(chat: LiveChat): LiveChat {
  open.delete(chat.id)
  open.set(chat.id, chat)
  for (const old of open.values()) {
    if (open.size <= KEPT) break
    if (old !== chat && old.isIdle && !held.has(old)) open.delete(old.id)
  }
  return chat
}

// ---- who is being answered ----

/** Chats that are being answered. True when the answer waits for the person. */
export const answering = createOwn<ReadonlyMap<string, boolean>>(new Map())
/** Chats with a reply that nobody has seen yet. */
export const unseen = createKept<string[]>('unseen', [])

type Listener = (chat: string, replies: Message[] | null) => void
const listeners = new Set<Listener>()

/** Called when a chat has its replies. They are null when it was not open in this window. */
export function onAnswered(listener: Listener): () => void {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}

const watcher = {
  first({ id }: LiveChat) {
    navigate(addressOf(id), { replace: location.pathname === '/' })
  },
  undone({ id }: LiveChat) {
    if (location.pathname === addressOf(id)) navigate('/', { replace: true })
  },
  began(chat: LiveChat) {
    answering.set(now => new Map(now).set(chat.id, false))
    lookAgain()
  },
  ended(chat: LiveChat, replies: Message[]) {
    answered(chat.id, replies)
  },
}

function answered(id: string, replies: Message[] | null): void {
  answering.set(now => new Map([...now].filter(([chat]) => chat !== id)))
  if (!open.get(id)?.isShown || document.hidden) unseen.set(now => [...now.filter(chat => chat !== id), id].slice(-200))
  for (const listener of listeners) listener(id, replies)
}

export function seen(id: string): void {
  if (unseen.get().includes(id)) unseen.set(now => now.filter(chat => chat !== id))
}

let timer = 0

/** The chat on the page tells by itself. All others are asked about as long as there are any. */
export async function look(): Promise<void> {
  clearTimeout(timer)
  if (!me.get()) return
  let runs
  try {
    runs = await call('GET /runs')
  } catch {
    return lookAgain()
  }
  const now = new Map(runs.map(run => [run.chat_id, run.waiting]))
  const before = answering.get()
  const over = [...before.keys()].filter(id => !now.has(id) && !open.get(id)?.state.get().run)
  for (const [id, chat] of open) if (chat.state.get().run) now.set(id, now.get(id) ?? false)
  if ([...before].join() !== [...now].join()) answering.set(now)
  for (const id of over) {
    answered(id, null)
    open.get(id)?.refresh()
  }
  if (over.length) changed('/chats')
  if (now.size) lookAgain()
}

function lookAgain(): void {
  clearTimeout(timer)
  timer = window.setTimeout(() => void look(), LOOK_MS)
}

/** From now on, until the returned function is called. */
export function keepWatch(): () => void {
  void look()
  const back = () => document.hidden || void look()
  const closing = () => open.forEach(chat => chat.closing())
  document.addEventListener('visibilitychange', back)
  window.addEventListener('pagehide', closing)
  const stop = [
    () => document.removeEventListener('visibilitychange', back),
    () => window.removeEventListener('pagehide', closing),
    () => clearTimeout(timer),
    onNews(news => {
      if ('asked' in news) return open.get(news.asked)?.refresh() // when it is on the page, the reply is followed here too
      if (!('chat' in news)) return
      open.get(news.chat)?.refresh()
      void look()
    }),
  ]
  return () => stop.forEach(end => end())
}
