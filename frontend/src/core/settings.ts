import { call, sentence } from '../api/client'
import type { Me, UserSettings } from '../api/types'
import { createStore, useStore } from './store'
import { toast } from './toasts'

/** Who is here, with their settings. Null until someone is signed in. */
export const me = createStore<Me | null>(null)

export function useMe(): Me {
  const now = useStore(me)
  if (!now) throw new Error('Only shown to someone who is signed in')
  return now
}

export const settings = (): UserSettings | undefined => me.get()?.settings

export function useSettings<T>(pick: (settings: UserSettings) => T): T {
  return useStore(me, now => pick(now!.settings))
}

let saving = Promise.resolve()

/** Shown at once and saved right after. When that fails, the old value comes back and a message says why. */
export async function changeSettings(changes: Partial<UserSettings>): Promise<void> {
  const before = settings()
  if (!before) return
  apply({ ...before, ...changes, ui: { ...before.ui, ...changes.ui } })
  // One after the other, so an older answer never overwrites a newer choice.
  const save = saving.then(async () => {
    try {
      const saved = await call('PATCH /settings', { body: changes })
      if (saving === save) apply(saved)
    } catch (error) {
      if (saving === save) apply(before)
      toast(sentence(error), { bad: true })
    }
  })
  saving = save
  await save
}

function apply(changed: UserSettings): void {
  me.set(now => now && { ...now, settings: changed })
}

/** One of the interface's own settings. Setting null goes back to the default. */
export function useUi<T>(name: string, fallback: T): [value: T, set: (value: T | null) => void] {
  const value = useStore(me, now => now?.settings.ui[name] as T | undefined) ?? fallback
  return [value, next => void changeSettings({ ui: { [name]: next } })]
}

export function ui<T>(name: string, fallback: T): T {
  return (settings()?.ui[name] as T | undefined) ?? fallback
}
