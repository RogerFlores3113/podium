// Answers of the server, kept while the window is open. Shown at once, then asked for again when they may be old.
import { useEffect, useMemo, useSyncExternalStore } from 'react'
import { createStore, useStore, type Store } from '../core/store'
import { onNews, tellTabs } from '../core/tabs'
import { ApiError, call, type Answer, type Args, type Route } from './client'

export interface Loaded<T> {
  data: T | undefined
  /** Why the last try failed. `data` still holds what came before it. */
  error: ApiError | null
  loading: boolean
}

interface Entry {
  path: string // without the verb and the values, for example /projects/{project_id}
  store: Store<Loaded<unknown>>
  ask: () => Promise<unknown>
  users: number
  at: number // when the last answer came. 0: there is none, or something changed since
  round: number // answers of earlier rounds are dropped
  running: Promise<void> | null // the newest round, while there is no answer to it
}

const FRESH_MS = 5_000
const entries = new Map<string, Entry>()

type Readable = Extract<Route, `GET ${string}`>
type Values<R extends Route> = Omit<Args<R>, 'signal'>
type Given<R extends Route> = object extends Values<R> ? [args?: Values<R> | null] : [args: Values<R> | null]

/** What the route answers. `null` instead of the values means: not yet. */
export function useData<R extends Readable>(route: R, ...[args]: Given<R>): Loaded<Answer<R>> & { again: () => void } {
  const entry = args === null ? NOTHING : entryFor(route, args)
  useEffect(() => {
    if (entry !== NOTHING) return use(entry)
  }, [entry])
  const loaded = useStore(entry.store) as Loaded<Answer<R>>
  return { ...loaded, again: () => void load(entry) }
}

/** Several answers of one route at once, for example the pages of a list. */
export function useEach<R extends Readable>(route: R, all: Values<R>[]): Loaded<Answer<R>>[] {
  const { get, subscribe } = useMemo(() => together(all.map(args => entryFor(route, args))), [route, all])
  return useSyncExternalStore(subscribe, get) as Loaded<Answer<R>>[]
}

function together(some: Entry[]) {
  let last: Loaded<unknown>[] = []
  return {
    get() {
      const now = some.map(entry => entry.store.get())
      if (now.some((loaded, index) => loaded !== last[index])) last = now
      return last
    },
    subscribe(listener: () => void) {
      const ends = some.flatMap(entry => [entry.store.subscribe(listener), use(entry)])
      return () => ends.forEach(end => end())
    },
  }
}

/** Someone shows this answer from now on, until the returned function is called. */
function use(entry: Entry): () => void {
  entry.users++
  refresh(entry)
  return () => void entry.users--
}

/** Asks again when the answer may be old, unless a newer one is on its way. */
function refresh(entry: Entry): void {
  if (!entry.running && Date.now() - entry.at > FRESH_MS) void load(entry)
}

/** The same answer outside of a component. Asked for only when there is none that is still right, nor one on its way. */
export async function dataOf<R extends Readable>(route: R, ...[args]: Given<R>): Promise<Answer<R>> {
  const entry = entryFor(route, args)
  if (!entry.at && !entry.running) void load(entry)
  while (!entry.at && entry.running) await entry.running // a newer round can begin meanwhile
  const { data, error } = entry.store.get()
  if (data === undefined) throw error
  return data as Answer<R>
}

/** What is known right now, without asking. */
export function knownData<R extends Readable>(route: R, ...[args]: Given<R>): Answer<R> | undefined {
  return entries.get(keyOf(route, args))?.store.get().data as Answer<R> | undefined
}

/** Show a change before the server confirmed it. */
export function setData<R extends Readable>(route: R, args: Values<R> | undefined, change: (now: Answer<R>) => Answer<R>): void {
  const entry = entries.get(keyOf(route, args))
  entry?.store.set(now => (now.data === undefined ? now : { ...now, data: change(now.data as Answer<R>) }))
}

/** Something under these paths changed: `/projects` also covers `/projects/{project_id}`. Other tabs are told. */
export function changed(...paths: string[]): void {
  tellTabs({ changed: paths })
  forget(paths)
}

/** For the end of a session: the next person must not see any of it. */
export function forgetEverything(): void {
  entries.clear()
}

function forget(paths: string[]): void {
  for (const entry of entries.values()) {
    if (!paths.some(path => entry.path === path || entry.path.startsWith(`${path}/`))) continue
    entry.at = 0
    if (entry.users || entry.running) void load(entry) // what is on its way may be from before the change
  }
}

function keyOf(route: Route, args: unknown): string {
  return `${route} ${JSON.stringify(args ?? {})}`
}

function entryFor<R extends Readable>(route: R, args: unknown): Entry {
  const key = keyOf(route, args)
  const known = entries.get(key)
  if (known) return known
  const ask = () => (call as (route: Route, args?: unknown) => Promise<unknown>)(route, args)
  const entry = newEntry(route.slice(4), ask, true)
  entries.set(key, entry)
  return entry
}

function newEntry(path: string, ask: Entry['ask'], loading: boolean): Entry {
  const store = createStore<Loaded<unknown>>({ data: undefined, error: null, loading })
  return { path, store, ask, users: 0, at: 0, round: 0, running: null }
}

const NOTHING = newEntry('', async () => undefined, false)

function load(entry: Entry): Promise<void> {
  const running = nextRound(entry).finally(() => {
    if (entry.running === running) entry.running = null
  })
  entry.running = running
  return running
}

async function nextRound(entry: Entry): Promise<void> {
  const round = ++entry.round
  entry.store.set(now => (now.loading ? now : { ...now, loading: true }))
  try {
    const data = await entry.ask()
    if (round !== entry.round) return
    entry.at = Date.now()
    entry.store.set(now => ({ data: same(now.data, data) ? now.data : data, error: null, loading: false }))
  } catch (error) {
    if (round !== entry.round) return
    entry.at = 0
    entry.store.set(now => ({ data: now.data, error: error as ApiError, loading: false }))
  }
}

/** An unchanged answer must not draw anything again. */
function same(a: unknown, b: unknown): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

onNews(news => 'changed' in news && forget(news.changed))
if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return
    for (const entry of entries.values()) if (entry.users) refresh(entry)
  })
}
