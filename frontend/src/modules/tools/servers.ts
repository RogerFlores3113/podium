// Tool servers: the list of them, and what can be done with one.
import { useEffect } from 'react'
import { call, sentence, type ApiError } from '../../api/client'
import { changed, setData, useData } from '../../api/data'
import type { ServerChanges, ServerOut } from '../../api/schema'
import { many } from '../../core/format'
import { takeAway } from '../../core/leaving'
import { toast } from '../../core/toasts'

export type Server = ServerOut
export type Rule = 'allow' | 'ask' | 'off'

export const RULES: readonly { value: Rule; name: string }[] = [
  { value: 'allow', name: 'Always allow' },
  { value: 'ask', name: 'Ask first' },
  { value: 'off', name: 'Off' },
]

const LOOK_MS = 700

/** All of them. While one is still starting, it is looked at again every moment. */
export function useServers() {
  const servers = useData('GET /mcp/servers')
  const { data, loading, again } = servers
  const isWaiting = !loading && (data?.some(({ state }) => state === 'starting') ?? false)
  useEffect(() => {
    if (!isWaiting) return
    const timer = setTimeout(again, LOOK_MS)
    return () => clearTimeout(timer)
  }, [isWaiting, again])
  return servers
}

export async function changeServer({ id }: Server, changes: ServerChanges): Promise<boolean> {
  try {
    show(await call('PATCH /mcp/servers/{server_id}', { server_id: id, body: changes }))
    return true
  } catch (error) {
    toast(sentence(error), { bad: true })
    changed('/mcp/servers')
    return false
  }
}

export async function restart({ id }: Server): Promise<void> {
  await tried(async () => show(await call('POST /mcp/servers/{server_id}/restart', { server_id: id })))
}

export async function signOut({ id }: Server): Promise<void> {
  await tried(async () => show(await call('POST /mcp/servers/{server_id}/sign-out', { server_id: id })))
}

export function removeServer({ id, name }: Server): void {
  takeAway({
    ids: [id],
    words: `${name} was removed.`,
    async remove() {
      await call('DELETE /mcp/servers/{server_id}', { server_id: id })
      changed('/mcp/servers')
    },
  })
}

/** Goes to the page of the service, which sends the browser back to /sign-in/finish. Gives back why it cannot. */
export async function signIn({ id }: Server, client: { client_id?: string; client_secret?: string } = {}): Promise<ApiError | null> {
  try {
    const { url } = await call('POST /mcp/servers/{server_id}/sign-in', { server_id: id, body: client })
    window.open(url, '_self')
    return null
  } catch (error) {
    return error as ApiError
  }
}

/** How it is doing, in a few words. When something is wrong, the server's own words say what. */
export function aboutServer({ state, message, tools }: Server): string {
  if (state === 'off') return 'Off'
  if (state === 'starting') return 'Starting…'
  if (state !== 'ready') return message ?? ''
  const usable = tools.filter(({ rule }) => rule !== 'off').length
  const news = tools.filter(tool => tool.changed).length
  return `${many(usable, 'tool')}${news ? ` · ${news} changed since you allowed them` : ''}`
}

/** The command the way it is typed, so that it is clear where every argument begins and ends. */
export function commandLine(command: string, args: readonly string[]): string {
  return [command, ...args].map(word => (/^[\w@%+=:,./-]+$/.test(word) ? word : `"${visible(word.replace(/[\\"]/g, '\\$&'))}"`)).join(' ')
}

// Control characters, those that turn the direction of the text around, and every space but the plain one.
const HIDDEN = /[\p{C}\p{Zl}\p{Zp}]|(?! )\p{Zs}/gu

/** The text with a sign for every character that could not be seen. */
function visible(text: string): string {
  return text.replace(HIDDEN, one => (one === '\n' ? '\\n' : `\\u{${one.codePointAt(0)!.toString(16)}}`))
}

/** What is started or called, in full: the command or the address, the folder, and what it is given. */
export function inFull({ command, args, cwd, url }: Pick<Server, 'command' | 'args' | 'cwd' | 'url'>, given: readonly string[]): string {
  return [command ? commandLine(command, args) : visible(url!), ...(cwd ? [`in ${visible(cwd)}`] : []), ...given.map(visible)].join('\n')
}

function show(server: Server): void {
  setData('GET /mcp/servers', undefined, now => now.map(one => (one.id === server.id ? server : one)))
  changed('/mcp/servers')
}

async function tried(run: () => Promise<void>): Promise<void> {
  try {
    await run()
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}
