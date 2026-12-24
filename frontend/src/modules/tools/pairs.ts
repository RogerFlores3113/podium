// Variables and headers as lines of text. Values that are saved cannot be read again, so dots stand for them.

export const SAVED = '••••••'
export type Sign = '=' | ':'

/** The lines for what is there: "GITHUB_TOKEN=••••••" or "Authorization: ••••••". */
export function linesFor(names: readonly string[], sign: Sign): string {
  return names.map(name => `${name}${sign === ':' ? ': ' : sign}${SAVED}`).join('\n')
}

/** What is different from before: new values, and null for what was taken out. An answer of null: a line is not a pair. */
export function changesIn(text: string, sign: Sign, names: readonly string[]): Record<string, string | null> | null {
  const changes: Record<string, string | null> = Object.fromEntries(names.map(name => [name, null]))
  for (const line of text.split('\n')) {
    if (!line.trim()) continue
    const at = line.indexOf(sign)
    const name = line.slice(0, Math.max(at, 0)).trim()
    const value = line.slice(at + 1).trim()
    if (!name || !value) return null
    if (value === SAVED && names.includes(name)) delete changes[name]
    else changes[name] = value
  }
  return changes
}
