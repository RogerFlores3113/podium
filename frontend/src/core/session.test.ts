import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { someone } from '../testing/people'
import { call } from '../api/client'
import { me } from './me'
import { recall } from './store'

const server = { code: 'right', token: 'fresh', calls: [] as string[] }
const refuse = (status: number, message: string, kind = 'signed_out') =>
  new Response(JSON.stringify({ error: { kind, message } }), { status })

beforeEach(() => {
  server.calls = []
  vi.resetModules()
  me.set(null)
  vi.stubGlobal('fetch', async (url: string, request: RequestInit) => {
    server.calls.push(url)
    const sent = (request.headers as Record<string, string>).Authorization
    if (url === '/api/session') {
      const { code } = JSON.parse(String(request.body))
      return code === server.code ? new Response(JSON.stringify({ token: server.token })) : refuse(401, 'This link was used already.')
    }
    if (url === '/api/welcome') return new Response(JSON.stringify({ mode: 'local', version: '1', takes_password: false }))
    return sent === `Bearer ${server.token}` ? new Response(JSON.stringify(someone())) : refuse(401, 'Sign in again.')
  })
})
/** A window that a test has opened hears nothing in the next one. */
const listeners: [string, EventListenerOrEventListenerObject][] = []
beforeEach(() => {
  const add = window.addEventListener.bind(window)
  vi.spyOn(window, 'addEventListener').mockImplementation((type: string, listener: EventListenerOrEventListenerObject) => {
    listeners.push([type, listener])
    add(type, listener)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
  for (const [type, listener] of listeners.splice(0)) window.removeEventListener(type, listener)
})

/** A window that has just been opened. */
const opened = async () => ({ ...(await import('./session')), ...(await import('./me')), ...(await import('../api/client')) })

test('the code in the address signs in and does not stay in the address', async () => {
  history.replaceState(null, '', '/#code=right')
  const window = await opened()
  await window.begin()
  expect(window.session.get().phase).toBe('in')
  expect(location.hash).toBe('')
  expect(recall('session')).toBe('fresh')
})

test('a link that is pasted into a tab with Podium in it signs in as well', async () => {
  const window = await opened()
  await window.begin()
  expect(window.session.get().phase).toBe('out')
  location.hash = '#code=right'
  await vi.waitFor(() => expect(window.session.get().phase).toBe('in'))
  expect(location.hash).toBe('')
})

test('a code that was used before does not end the session of an earlier visit', async () => {
  localStorage.setItem('podium.session', '"fresh"')
  history.replaceState(null, '', '/#code=used')
  const window = await opened()
  await window.begin()
  expect(window.session.get().phase).toBe('in')
})

test('without a session the door is shown, with the reason when a code failed', async () => {
  history.replaceState(null, '', '/#code=used')
  const window = await opened()
  await window.begin()
  expect(window.session.get()).toMatchObject({ phase: 'out', problem: 'This link was used already.', welcome: { mode: 'local' } })
})

test('a session that ended is an ordinary thing and needs no reason', async () => {
  localStorage.setItem('podium.session', '"old"')
  const window = await opened()
  await window.begin()
  expect(window.session.get()).toMatchObject({ phase: 'out', problem: '' })
  expect(recall('session')).toBeUndefined()
})

test('a session refused in the middle of the work leads to the door', async () => {
  history.replaceState(null, '', '/#code=right')
  const window = await opened()
  await window.begin()
  server.token = 'another'
  await expect(window.call('GET /chats')).rejects.toThrow()
  expect(window.session.get().phase).toBe('out')
  expect(window.me.get()).toBeNull()
  server.token = 'fresh'
})

test('someone who signs out leaves nothing in this browser, and what they deleted is deleted', async () => {
  history.replaceState(null, '', '/#code=right')
  const window = await opened()
  const { toast } = await import('./toasts')
  await window.begin()
  localStorage.setItem('podium.draft.1', '"half a letter"')
  localStorage.setItem('other', 'stays')
  toast('Chat deleted.', { onEnd: () => void window.call('POST /chats/delete', { body: { ids: ['1'] } }) })
  window.signOut()
  await vi.waitFor(() => expect(server.calls).toContain('/api/chats/delete'))
  expect(window.session.get().phase).toBe('out')
  expect(Object.keys(localStorage)).toEqual(['other'])
})

test('when Podium does not run, the door says so and the session is kept', async () => {
  localStorage.setItem('podium.session', '"fresh"')
  vi.stubGlobal('fetch', async () => Promise.reject(new TypeError('no')))
  const window = await opened()
  await window.begin()
  expect(window.session.get()).toMatchObject({ phase: 'out', problem: expect.stringMatching(/still running/) })
  expect(recall('session')).toBe('fresh')
  await expect(call('GET /me')).rejects.toThrow()
})

test('a window that stays open gets a new key for pictures when somebody looks at it again', async () => {
  history.replaceState(null, '', '/#code=right')
  const window = await opened()
  await window.begin()
  const look = () => document.dispatchEvent(new Event('visibilitychange'))
  const asked = () => server.calls.filter(url => url === '/api/me').length
  look()
  await new Promise(done => setTimeout(done, 5))
  expect(asked()).toBe(1)
  vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 13 * 3600_000)
  look()
  await vi.waitFor(() => expect(asked()).toBe(2))
})

test('a window with an old session does not end the newer one of another window', async () => {
  history.replaceState(null, '', '/#code=right')
  const window = await opened()
  await window.begin()
  localStorage.setItem('podium.session', '"newer"')
  server.token = 'newer'
  await expect(window.call('GET /chats')).rejects.toThrow()
  expect(window.session.get().phase).toBe('out')
  expect(recall('session')).toBe('newer')
  server.token = 'fresh'
})

test('signing out in one window clears what the others have, but not for someone who signed in since', async () => {
  history.replaceState(null, '', '/#code=right')
  const window = await opened()
  await window.begin()
  const other = new BroadcastChannel('podium')
  localStorage.setItem('podium.draft.1', '"typed a moment ago"')
  other.postMessage({ signedOut: true })
  await vi.waitFor(() => expect(window.session.get().phase).toBe('out'))
  expect(Object.keys(localStorage)).toEqual([])
  await window.signIn({ code: 'right' })
  localStorage.setItem('podium.session', '"of the next person"')
  localStorage.setItem('podium.draft.2', '"theirs"')
  other.postMessage({ signedOut: true })
  await vi.waitFor(() => expect(window.session.get().phase).toBe('out'))
  expect(recall('draft.2')).toBe('theirs')
  other.close()
})
