import type { Me } from '../api/types'
import { createStore, useStore, type Store } from './store'

/** Who is here, with their settings. Null until someone is signed in. */
export const me = createStore<Me | null>(null)

export function useMe(): Me {
  const now = useStore(me)
  if (!now) throw new Error('Only shown to someone who is signed in')
  return now
}

/** A store that begins anew when the person leaves: the next one must not see any of it. */
export function createOwn<T>(value: T): Store<T> {
  const store = createStore(value)
  me.subscribe(() => me.get() ?? store.set(() => value))
  return store
}
