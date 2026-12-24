import { matches } from './keys'
import type { Command } from './module'
import { slot } from './registry'
import { ui } from './settings'

/** Shortcuts people chose themselves, by command. An empty text means: none. */
export type OwnKeys = Record<string, string>

export function keysFor({ id, keys }: Command): string[] {
  const own = ui<OwnKeys>('keys', {})[id]
  if (own !== undefined) return own ? [own] : []
  return typeof keys === 'string' ? [keys] : (keys ?? [])
}

export function command(id: string): Command | undefined {
  return slot('command').find(item => item.id === id)
}

export function run(id: string): void {
  command(id)?.run()
}

/** Listens for shortcuts in the whole window. Whatever has the focus gets the key first. */
export function startShortcuts(): () => void {
  const pressed = (event: KeyboardEvent) => {
    if (event.defaultPrevented || document.querySelector('dialog[open]')) return
    const wanted = slot('command').find(item => keysFor(item).some(keys => matches(keys, event)) && (item.when?.() ?? true))
    if (!wanted) return
    event.preventDefault()
    // Held down a moment too long, "Send now" would go on to allow a tool that nobody has seen.
    if (!event.repeat) wanted.run()
  }
  window.addEventListener('keydown', pressed)
  return () => window.removeEventListener('keydown', pressed)
}
