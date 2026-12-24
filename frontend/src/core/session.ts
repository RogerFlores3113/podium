import { ApiError, authorize, call, sentence } from '../api/client'
import { forgetEverything } from '../api/data'
import type { Welcome } from '../api/types'
import { me } from './me'
import { createStore, forgetAll, recall, remember } from './store'
import { onNews, tellTabs } from './tabs'
import { endToasts } from './toasts'

export type Session =
  | { phase: 'starting' }
  | { phase: 'in' }
  | { phase: 'out'; welcome: Welcome | null; problem: string }

export const session = createStore<Session>({ phase: 'starting' })

let token = recall<string>('session') ?? null
const keep = (value: string | null) => {
  token = value
  remember('session', value ?? undefined)
}

/** `podium` opens the browser with a code that works once. Otherwise the session of the last visit goes on. */
export async function begin(): Promise<void> {
  authorize(() => token, leave)
  const code = /^#code=(.+)$/.exec(location.hash)?.[1]
  let problem = ''
  if (code) {
    history.replaceState(null, '', location.pathname + location.search)
    problem = await signIn({ code })
    if (!problem) return
  }
  if (token) {
    const failed = await enter()
    if (!failed) return
    if (failed.kind !== 'signed_out') problem = failed.message
  }
  await showDoor(problem)
}

/** Gives back what went wrong, as a sentence, or nothing. */
export async function signIn(how: { code: string } | { password: string }): Promise<string> {
  try {
    keep((await call('POST /session', { body: how })).token)
  } catch (error) {
    return sentence(error)
  }
  const failed = await enter()
  return failed ? failed.message : ''
}

export async function signInAsGuest(): Promise<string> {
  try {
    keep((await call('POST /guest/session')).token)
  } catch (error) {
    return sentence(error)
  }
  const failed = await enter()
  return failed ? failed.message : ''
}

export function signOut(): void {
  endToasts() // some of them still have something to do on the server
  tellTabs({ signedOut: true })
  leave()
  forgetAll()
}

async function enter(): Promise<ApiError | null> {
  try {
    me.set(await call('GET /me'))
    session.set({ phase: 'in' })
    return null
  } catch (error) {
    return error as ApiError
  }
}

/** The session ended. What is typed stays in this browser. */
function leave(): void {
  if (!token && session.get().phase === 'out') return
  keep(null)
  forgetEverything()
  me.set(null)
  void showDoor('')
}

async function showDoor(problem: string): Promise<void> {
  session.set({ phase: 'out', welcome: null, problem })
  try {
    const welcome = await call('GET /welcome')
    session.set(now => (now.phase === 'out' ? { ...now, welcome } : now))
  } catch (error) {
    session.set(now => (now.phase === 'out' ? { ...now, problem: sentence(error) } : now))
  }
}

onNews(news => 'signedOut' in news && leave())
