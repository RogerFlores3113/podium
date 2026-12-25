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

/** Somebody else keeps this sign-in and hands out what proves it. */
export interface Account {
  token(): Promise<string | null>
  signOut(): Promise<unknown>
}
let account: Account | null = null

let token = recall<string>('session') ?? null
const keep = (value: string) => {
  token = value
  remember('session', value)
}

const CODE = /^#code=(.+)$/

/** `podium` opens the browser with a code that works once. Otherwise the session of the last visit goes on. */
export async function begin(): Promise<void> {
  authorize(proof, leave)
  document.addEventListener('visibilitychange', askAgain)
  window.addEventListener('hashchange', beginAgain)
  const code = CODE.exec(location.hash)?.[1]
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

/** A link that is pasted into a tab with Podium in it does not load the page again. */
function beginAgain(): void {
  if (CODE.test(location.hash)) void begin()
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

export async function signInWith(made: Account): Promise<string> {
  account = made
  const failed = await enter()
  if (failed) account = null
  return failed ? failed.message : ''
}

async function proof(): Promise<string | null> {
  if (token || !account) return token
  const fresh = await account.token()
  if (!fresh) leave() // signed out somewhere else
  return fresh
}

export function signOut(): void {
  endToasts() // some of them still have something to do on the server
  void account?.signOut()
  tellTabs({ signedOut: true })
  leave()
  forgetAll()
}

/** On a server, the key in the addresses of pictures ends after a week, and a window can be open for longer. */
const OLD_MS = 12 * 3600_000
let heardAt = 0
function askAgain(): void {
  if (document.visibilityState === 'visible' && session.get().phase === 'in' && Date.now() - heardAt > OLD_MS) void enter()
}

async function enter(): Promise<ApiError | null> {
  try {
    me.set(await call('GET /me'))
    heardAt = Date.now()
    session.set({ phase: 'in' })
    return null
  } catch (error) {
    return error as ApiError
  }
}

/** The session ended. What is typed stays in this browser. */
function leave(): void {
  if (!token && session.get().phase === 'out') return
  account = null
  // Another window may have a newer session by now.
  if (recall('session') === token) remember('session', undefined)
  token = null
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

onNews(news => {
  if (!('signedOut' in news)) return
  leave()
  if (recall('session') === undefined) forgetAll() // unless someone else has signed in since
})
