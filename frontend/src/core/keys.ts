// Shortcuts are written like "mod+shift+o". "mod" is Command on a Mac and Ctrl everywhere else.

export const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform)

interface Wanted {
  key: string
  mod: boolean
  ctrl: boolean
  alt: boolean
  shift: boolean
}

function parse(keys: string): Wanted {
  const steps = keys.toLowerCase().split('+')
  const has = (name: string) => steps.includes(name)
  const ctrl = has('ctrl')
  // Without a Command key, Ctrl does the work of both.
  return { key: steps.at(-1) || '+', mod: has('mod') || (ctrl && !isMac), ctrl: ctrl && isMac, alt: has('alt'), shift: has('shift') }
}

/** The key by its letter, or by its place where the layout or Option gives something that is not on a Latin keyboard. */
function keyOf(event: KeyboardEvent): string {
  if (/^[\x21-\x7e]$/.test(event.key)) return event.key.toLowerCase()
  const place = /^(?:Key|Digit)(\w)$/.exec(event.code)
  return (place?.[1] ?? (event.key === ' ' ? 'space' : event.key)).toLowerCase()
}

/** Someone who writes Japanese, Chinese or Korean uses Enter, Esc and the arrows to choose words. */
export function isComposing(event: KeyboardEvent): boolean {
  return event.isComposing || event.keyCode === 229
}

export function matches(keys: string, event: KeyboardEvent): boolean {
  if (isComposing(event)) return false
  const wanted = parse(keys)
  const isSign = /^[^a-z0-9]$/.test(wanted.key) // on some layouts a sign needs Shift
  return (
    keyOf(event) === wanted.key &&
    wanted.mod === (isMac ? event.metaKey : event.ctrlKey) &&
    wanted.ctrl === (isMac && event.ctrlKey) &&
    wanted.alt === event.altKey &&
    (wanted.shift === event.shiftKey || (isSign && !wanted.shift))
  )
}

/** What was pressed, written the same way. Null while only Shift, Ctrl and the like are down. */
export function keysOf(event: KeyboardEvent): string | null {
  if (['Shift', 'Control', 'Alt', 'Meta', 'Dead'].includes(event.key) && !/^(Key|Digit)/.test(event.code)) return null
  const mod = isMac ? event.metaKey : event.ctrlKey
  const steps = [mod && 'mod', isMac && event.ctrlKey && 'ctrl', event.altKey && 'alt', event.shiftKey && 'shift', keyOf(event)]
  return steps.filter(Boolean).join('+')
}

const NAMES: Record<string, [mac: string, other: string]> = {
  mod: ['⌘', 'Ctrl'],
  ctrl: ['⌃', 'Ctrl'],
  alt: ['⌥', 'Alt'],
  shift: ['⇧', 'Shift'],
  enter: ['↩', 'Enter'],
  escape: ['Esc', 'Esc'],
  backspace: ['⌫', 'Backspace'],
  arrowup: ['↑', '↑'],
  arrowdown: ['↓', '↓'],
  arrowleft: ['←', '←'],
  arrowright: ['→', '→'],
}

/** How the shortcut is shown: ⌘⇧O on a Mac, Ctrl+Shift+O elsewhere. */
export function shown(keys: string): string {
  const steps = keys.toLowerCase().split('+').filter(Boolean)
  if (keys.endsWith('+')) steps.push('+') // the key itself, not a sign between two
  return steps.map(step => NAMES[step]?.[isMac ? 0 : 1] ?? step[0]!.toUpperCase() + step.slice(1)).join(isMac ? '' : '+')
}
