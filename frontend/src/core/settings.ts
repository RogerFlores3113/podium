import { call, sentence } from '../api/client'
import type { UserSettings } from '../api/types'
import { me } from './me'
import { useStore } from './store'
import { onNews, tellTabs } from './tabs'
import { toast } from './toasts'

export const settings = (): UserSettings | undefined => me.get()?.settings

export function useSettings<T>(pick: (settings: UserSettings) => T): T {
  return useStore(me, now => pick(now!.settings))
}

let saving: Promise<unknown> = Promise.resolve()

/** Shown at once and saved right after. When that fails, the old value comes back, a message says why, and it answers false. */
export async function changeSettings(changes: Partial<UserSettings>): Promise<boolean> {
  const before = settings()
  if (!before) return false
  apply({ ...before, ...changes, ui: { ...before.ui, ...changes.ui } })
  // One after the other, so an older answer never overwrites a newer choice.
  const save = saving.then(async () => {
    try {
      const saved = await call('PATCH /settings', { body: changes })
      if (saving === save) apply(saved)
      tellTabs({ settings: true })
      return true
    } catch (error) {
      if (saving === save) apply(before)
      toast(sentence(error), { bad: true })
      return false
    }
  })
  saving = save
  return save
}

/** For what the server changes by itself: a new provider can bring a model for pictures, which is then chosen. */
export function renewSettings(): Promise<void> {
  tellTabs({ settings: true })
  return renew()
}

onNews(news => 'settings' in news && me.get() && void renew())

function renew(): Promise<void> {
  const renewal = saving.then(async () => {
    const now = await call('GET /me').catch(() => null)
    if (now && saving === renewal) apply(now.settings)
  })
  saving = renewal
  return renewal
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
