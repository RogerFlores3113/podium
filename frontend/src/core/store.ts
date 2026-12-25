import { useSyncExternalStore } from 'react'

/** A value that lives outside React. A component is drawn again only when the part it reads changes. */
export interface Store<T> {
  get(): T
  set(next: T | ((now: T) => T)): void
  subscribe(listener: () => void): () => void
}

export function createStore<T>(value: T): Store<T> {
  const listeners = new Set<() => void>()
  return {
    get: () => value,
    set(next) {
      const changed = typeof next === 'function' ? (next as (now: T) => T)(value) : next
      if (Object.is(changed, value)) return
      value = changed
      for (const listener of listeners) listener()
    },
    subscribe(listener) {
      listeners.add(listener)
      return () => void listeners.delete(listener)
    },
  }
}

/** `pick` must give back the same thing for the same value: make new arrays and objects outside of it. */
export function useStore<T>(store: Store<T>): T
export function useStore<T, S>(store: Store<T>, pick: (value: T) => S): S
export function useStore<T, S>(store: Store<T>, pick?: (value: T) => S): T | S {
  return useSyncExternalStore(store.subscribe, () => (pick ? pick(store.get()) : store.get()))
}

const resets = new Set<() => void>()

/** A store that this browser remembers: widths, the last model, what was folded. */
export function createKept<T>(name: string, fallback: T): Store<T> {
  const store = createStore<T>(recall(name) ?? fallback)
  resets.add(() => store.set(() => fallback))
  return {
    ...store,
    set(next) {
      store.set(next)
      remember(name, store.get())
    },
  }
}

export function recall<T>(name: string): T | undefined {
  try {
    const text = localStorage.getItem(`podium.${name}`)
    return text === null ? undefined : (JSON.parse(text) as T)
  } catch {
    return undefined // blocked, or written by something else
  }
}

/** The names of everything Podium keeps in this browser. */
export function remembered(): string[] {
  try {
    return Object.keys(localStorage).filter(name => name.startsWith('podium.')).map(name => name.slice('podium.'.length))
  } catch {
    return []
  }
}

/** Drafts, choices, the session: everything of Podium in this browser. */
export function forgetAll(): void {
  for (const name of remembered()) remember(name, undefined)
  for (const reset of resets) reset()
}

/** `undefined` forgets it. A full or blocked storage is not worth stopping for. */
export function remember(name: string, value: unknown): void {
  try {
    if (value === undefined) localStorage.removeItem(`podium.${name}`)
    else localStorage.setItem(`podium.${name}`, JSON.stringify(value))
  } catch {}
}
