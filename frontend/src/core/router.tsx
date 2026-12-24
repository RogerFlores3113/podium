import { useMemo, useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent } from 'react'

const listeners = new Set<() => void>()
const moved = () => listeners.forEach(listener => listener())
if (typeof window !== 'undefined') window.addEventListener('popstate', moved)

export function navigate(path: string, { replace = false } = {}): void {
  if (path === location.pathname + location.search) return
  history[replace ? 'replaceState' : 'pushState'](null, '', path)
  moved()
}

export function usePath(): string {
  return useSyncExternalStore(subscribe, () => location.pathname)
}

/** One value after the question mark, for example `?at=` to show a message. */
export function useQueryValue(name: string): string | null {
  const search = useSyncExternalStore(subscribe, () => location.search)
  return useMemo(() => new URLSearchParams(search).get(name), [search, name])
}

/** Called whenever another address is shown. */
export function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}

/** `/projects/:id` against `/projects/7` gives `{ id: '7' }`. No match gives null. */
export function match(pattern: string, path: string): Record<string, string> | null {
  const wanted = pattern.split('/')
  const given = path.replace(/(.)\/$/, '$1').split('/')
  if (wanted.length !== given.length) return null
  const params: Record<string, string> = {}
  for (const [index, name] of wanted.entries()) {
    const value = given[index]!
    if (name.startsWith(':') && value) params[name.slice(1)] = plain(value)
    else if (name !== value) return null
  }
  return params
}

function plain(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value // someone cut the address in the middle of a letter
  }
}

/** A real link: it can be opened in a new tab, copied, and reached with the keyboard. */
export function Link({ to, onClick, children, ...rest }: { to: string } & AnchorHTMLAttributes<HTMLAnchorElement>) {
  const clicked = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event)
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    navigate(to)
  }
  return (
    <a href={to} onClick={clicked} {...rest}>
      {children}
    </a>
  )
}
