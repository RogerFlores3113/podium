// What the search window shows for a text: chats, messages, what modules find, and what can be done.
import { useEffect, useState } from 'react'
import { call, sentence } from '../../api/client'
import { useData } from '../../api/data'
import type { Chat } from '../../api/types'
import type { MessageFound } from '../../api/schema'
import { addressOf, freshChat } from '../../chat/open'
import { distance } from '../../core/find'
import { keysFor, command } from '../../core/commands'
import { ago } from '../../core/format'
import { shown } from '../../core/keys'
import { slot } from '../../core/registry'
import { navigate } from '../../core/router'

export interface Line {
  id: string
  name: string
  /** On the right: a date, or keys. */
  note?: string
  /** Under the name. What was found stands between \x02 and \x03. */
  snippet?: string
  /** Can be opened in a window of its own. */
  to?: string
  run(): void
}
export interface Group {
  name: string
  lines: Line[]
}

const LEAST = 2
const WAIT_MS = 80
const RECENT = 6
const PER_GROUP = 6

interface Findings {
  groups: Group[]
  /** Why chats could not be searched. */
  problem: string
}

export function useGroups(text: string): Findings & { searching: boolean } {
  const wanted = text.trim()
  const { data } = useData('GET /chats')
  const { found, problem, searching } = useFound(wanted)
  if (!wanted) return { groups: filled([{ name: 'Recent', lines: (data?.chats ?? []).slice(0, RECENT).map(chatLine) }, { name: 'Actions', lines: actions('') }]), problem: '', searching: false }
  return { groups: filled([...found, { name: 'Actions', lines: [...actions(wanted), about(wanted)] }]), problem, searching }
}

const filled = (groups: Group[]) => groups.filter(group => group.lines.length)

function goTo(to: string): Pick<Line, 'to' | 'run'> {
  return { to, run: () => navigate(to) }
}

const chatLine = (chat: Chat): Line => ({
  id: chat.id,
  name: chat.title || 'New chat',
  note: chat.archived_at ? 'Archived' : ago(chat.updated_at),
  ...goTo(addressOf(chat.id)),
})

const messageLine = ({ chat_id, title, message_id, snippet, archived, updated_at }: MessageFound): Line => ({
  id: message_id,
  name: title || 'New chat',
  note: archived ? 'Archived' : ago(updated_at),
  snippet,
  ...goTo(`${addressOf(chat_id)}?m=${message_id}`),
})

/** Commands, and pages of the settings by the words that describe them. */
function actions(text: string): Line[] {
  const commands = slot('command').filter(item => !item.hidden && (item.when?.() ?? true))
  const lines = commands.map(item => ({
    words: item.name,
    line: { id: `do ${item.id}`, name: item.name, note: keysFor(item).slice(0, 1).map(shown)[0], run: () => command(item.id)?.run() },
  }))
  if (!text) return lines.map(({ line }) => line)
  const pages = slot('settingsPage').map(page => ({
    words: `${page.name} ${page.words ?? ''}`,
    line: { id: `settings ${page.id}`, name: `Settings: ${page.name}`, ...goTo(`/settings/${page.id}`) },
  }))
  return best([...lines, ...pages], text)
}

/** Letters in between are fine as long as they are few, or every word would find everything. */
function best(all: { words: string; line: Line }[], text: string): Line[] {
  return all
    .map(({ words, line }) => ({ line, far: distance(words, text) }))
    .filter((hit): hit is { line: Line; far: number } => hit.far !== null && hit.far <= text.length + 12)
    .toSorted((a, b) => a.far - b.far)
    .slice(0, PER_GROUP)
    .map(({ line }) => line)
}

function about(text: string): Line {
  return {
    id: 'about',
    name: `New chat about “${text.length > 60 ? `${text.slice(0, 60)}…` : text}”`,
    run() {
      navigate('/')
      const { composer } = freshChat()
      const written = composer.text() // not sent yet, and nobody said that it may go
      composer.write(written.trim() ? `${written}\n\n${text}` : text, 'all')
      composer.focus()
    },
  }
}

/** Asks the server and the modules. What was found before stays until there is something newer. */
function useFound(text: string): { found: Group[]; problem: string; searching: boolean } {
  const [state, setState] = useState<Findings & { text: string }>({ text: '', groups: [], problem: '' })
  const isWanted = text.length >= LEAST
  useEffect(() => {
    if (!isWanted) return
    const stop = new AbortController()
    const timer = setTimeout(async () => {
      const findings = await find(text, stop.signal)
      if (!stop.signal.aborted) setState({ text, ...findings })
    }, WAIT_MS)
    return () => {
      clearTimeout(timer)
      stop.abort()
    }
  }, [text, isWanted])
  const searching = isWanted && state.text !== text
  return { found: isWanted ? state.groups : [], problem: isWanted && !searching ? state.problem : '', searching }
}

async function find(text: string, signal: AbortSignal): Promise<Findings> {
  const finders = slot('finder').map(async finder => ({
    name: finder.name,
    lines: (await finder.find(text)).slice(0, PER_GROUP).map(({ id, name, note, run }) => ({ id: `found ${id}`, name, note, run })),
  }))
  const server = call('GET /search', { q: text, signal })
  const problem = server.then(() => '', sentence)
  const all = await Promise.allSettled([
    server.then(({ chats }) => ({ name: 'Chats', lines: chats.map(chatLine) })),
    server.then(({ messages }) => ({ name: 'Messages', lines: messages.map(messageLine) })),
    ...finders,
  ])
  // One that fails must not take the others with it.
  return { groups: filled(all.flatMap(result => (result.status === 'fulfilled' ? [result.value] : []))), problem: await problem }
}
