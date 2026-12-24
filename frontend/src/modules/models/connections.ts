// What can be done to a connection, shown at once.
import { call, sentence } from '../../api/client'
import { changed, setData } from '../../api/data'
import type { ConnectionChanges, NewConnection } from '../../api/schema'
import type { Connection, Preset } from '../../api/types'
import { many } from '../../core/format'
import { renewSettings } from '../../core/settings'
import { toast } from '../../core/toasts'
import { confirm } from '../../ui/dialog'

/** Fails with the provider's reason, and saves nothing then, unless told to save anyway. */
export async function connect(wanted: NewConnection): Promise<Connection> {
  const made = await call('POST /connections', { body: wanted })
  setData('GET /connections', undefined, now => [...now, made])
  changed('/connections')
  void renewSettings()
  return made
}

export async function changeConnection(id: string, changes: ConnectionChanges): Promise<Connection> {
  return keep(await call('PATCH /connections/{connection_id}', { connection_id: id, body: changes }))
}

function keep(saved: Connection): Connection {
  setData('GET /connections', undefined, now => now.map(one => (one.id === saved.id ? saved : one)))
  changed('/connections')
  void renewSettings()
  return saved
}

/** For changes that hardly ever fail: shown before the server has answered. False when it did not work. */
export async function changeAtOnce(id: string, changes: Pick<ConnectionChanges, 'name' | 'enabled' | 'options'>): Promise<boolean> {
  setData('GET /connections', undefined, now => now.map(one => (one.id === id ? ({ ...one, ...changes } as Connection) : one)))
  try {
    await changeConnection(id, changes)
    return true
  } catch (error) {
    changed('/connections')
    toast(sentence(error), { bad: true })
    return false
  }
}

/** Asks for the newest list of models. A failure is kept with the connection and shown there. */
export async function lookAgain(id: string): Promise<void> {
  try {
    keep(await call('POST /connections/{connection_id}/refresh', { connection_id: id }))
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}

/** True when it is gone. */
export async function removeConnection({ id, name }: Connection): Promise<boolean> {
  const text = 'Its key is deleted with it. Chats stay as they are.'
  if (!(await confirm({ title: `Remove ${name}?`, text, action: 'Remove', danger: true }))) return false
  try {
    await call('DELETE /connections/{connection_id}', { connection_id: id })
  } catch (error) {
    toast(sentence(error), { bad: true })
    return false
  }
  setData('GET /connections', undefined, now => now.filter(one => one.id !== id))
  changed('/connections')
  void renewSettings()
  return true
}

/** One place up or down. The order is the one in every list of models, and the first model is the one to begin with. */
export async function move(connections: readonly Connection[], id: string, by: 1 | -1): Promise<void> {
  const order = [...connections]
  const from = order.findIndex(one => one.id === id)
  const [moved] = order.splice(from, 1)
  order.splice(from + by, 0, moved!)
  setData('GET /connections', undefined, () => order)
  try {
    for (const [position, one] of order.entries()) await call('PATCH /connections/{connection_id}', { connection_id: one.id, body: { position } })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/connections')
}

/** The provider a pasted key belongs to, where its first letters say so. */
export function presetForKey(presets: readonly Preset[], key: string): Preset | undefined {
  const matches = presets.flatMap(preset => preset.key_prefixes.filter(start => key.trim().startsWith(start)).map(start => ({ preset, start })))
  return matches.toSorted((a, b) => b.start.length - a.start.length)[0]?.preset
}

const LOOPBACK = /^(127\.|localhost$|\[::1\]$)/

/** "9 models · key ends in 4kQA" */
export function aboutConnection({ models, has_key, key_env, key_hint, local, base_url }: Connection): string {
  const place = local && (LOOPBACK.test(new URL(base_url).hostname) ? 'on this computer' : 'on your network')
  const key = has_key && (key_env ? `key from ${key_env}` : key_hint ? `key ends in ${key_hint}` : 'has a key')
  const chat = models.filter(model => model.kind === 'chat').length
  const count = chat || models.filter(model => model.kind !== 'other').length // some places only draw or listen
  return [many(count, 'model'), place, key].filter(Boolean).join(' · ')
}

export const HEADERS_WRONG = 'Write one header per line, with a colon after its name.'

/** Null when a line is not a header. */
export function headersIn(text: string): Record<string, string> | null {
  const lines = text.split('\n').filter(line => line.trim())
  const pairs = lines.map(line => /^\s*([^\s:]+)\s*:\s*(.+?)\s*$/.exec(line))
  return pairs.every(pair => pair !== null) ? Object.fromEntries(pairs.map(pair => [pair[1]!, pair[2]!])) : null
}
