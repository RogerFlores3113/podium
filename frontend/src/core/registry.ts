import { me } from './me'
import type { Module, Slots } from './module'
import { createStore, useStore } from './store'

type Fills = { [Place in keyof Slots]?: Slots[Place][] }

const NONE: never[] = []
export const modules = createStore<Module[]>([])
const active = createStore<Fills>({})
const running = new Map<string, () => void>()

/** Later modules with an id that is taken are left out, so one from a folder cannot replace a built-in one by accident. */
export function register(...added: Module[]): void {
  modules.set(now => {
    const known = new Set(now.map(module => module.id))
    return [...now, ...added.filter(module => !known.has(module.id) && known.add(module.id))]
  })
}

/** What fills a place right now, in order. */
export function slot<Place extends keyof Slots>(place: Place): Slots[Place][] {
  return active.get()[place] ?? NONE
}

export function useSlot<Place extends keyof Slots>(place: Place): Slots[Place][] {
  return useStore(active, fills => fills[place] ?? NONE) as Slots[Place][]
}

/** Calls back when modules came or went. */
export const onFills = (listener: () => void): (() => void) => active.subscribe(listener)

export function isOn(module: Module): boolean {
  const now = me.get()
  if (!now || (module.works && !module.works(now))) return false
  return module.fixed || !((now.settings.ui.off as string[] | undefined) ?? NONE).includes(module.id)
}

/** For the few places where one built-in module makes room for another. */
export const isOnById = (id: string): boolean => modules.get().some(module => module.id === id && isOn(module))

/** What modules that are switched off take away from the model as well. */
export function takenAway(): { off: string[]; web?: false; memory?: false } {
  const missing = modules.get().filter(module => !isOn(module))
  return Object.assign({ off: missing.flatMap(module => module.tools ?? NONE) }, ...missing.map(module => module.whenOff))
}

let chosen = ''

function refresh(): void {
  const on = modules.get().filter(isOn)
  const ids = on.map(module => module.id).join(' ')
  if (ids === chosen) return
  chosen = ids
  const fills: Record<string, { order?: number }[]> = {}
  for (const module of on) {
    for (const [place, items] of Object.entries(module.fills)) (fills[place] ??= []).push(...(items as { order?: number }[]))
  }
  for (const items of Object.values(fills)) items.sort((a, b) => (a.order ?? 100) - (b.order ?? 100))
  active.set(fills as Fills)
  for (const [id, stop] of running) {
    if (on.some(module => module.id === id)) continue
    running.delete(id)
    stop()
  }
  for (const module of on) {
    if (module.start && !running.has(module.id)) running.set(module.id, module.start())
  }
}

modules.subscribe(refresh)
me.subscribe(refresh)
