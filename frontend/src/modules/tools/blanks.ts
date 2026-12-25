import type { BlankOut, FoundServer, NewServer } from '../../api/schema'

/** A value that is needed inside of another one has to be there. Anything else can stay out. */
export function isReady({ missing }: FoundServer, values: readonly string[]): boolean {
  return missing.every(({ placeholder }, at) => !placeholder || values[at]!.trim() !== '')
}

/** The server with everything the person typed in its place. */
export function filled(server: FoundServer, values: readonly string[]): NewServer {
  const { command, cwd, url } = server
  const made = { command, args: [...server.args], cwd, env: { ...server.env }, url, headers: { ...server.headers } }
  for (const [at, blank] of server.missing.entries()) put(made, blank, values[at]!.trim())
  return { name: server.name, ...made }
}

type Made = Pick<FoundServer, 'command' | 'args' | 'cwd' | 'env' | 'url' | 'headers'>

function put(made: Made, { field, key, placeholder }: BlankOut, value: string): void {
  // With a function, because dollar signs mean something in a text that replaces another.
  const into = (text: string) => text.replaceAll(placeholder, () => value)
  if (field === 'env' || field === 'headers') {
    const pairs = made[field]
    if (placeholder) pairs[key!] = into(pairs[key!]!)
    else if (value) pairs[key!] = value
    else delete pairs[key!]
  } else if (field === 'args') made.args = made.args.map(into)
  else made[field] = into(made[field]!)
}
