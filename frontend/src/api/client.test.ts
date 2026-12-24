import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiError, authorize, call, open, sentence } from './client'

const answer = (body: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(body), { status })
const fetched = vi.fn<typeof fetch>()

beforeEach(() => {
  fetched.mockReset().mockImplementation(async () => answer([]))
  vi.stubGlobal('fetch', fetched)
})
afterEach(() => {
  authorize(() => null, () => {})
  vi.unstubAllGlobals()
})

test('values go into the path, the query or the body, and the session goes along', async () => {
  authorize(async () => 'secret', () => {})
  await call('PATCH /chats/{chat_id}', { chat_id: 'a b', body: { title: 'New' } })
  await call('GET /chats', { limit: 5, before: null, archived: undefined })
  const [[first, request], [second]] = fetched.mock.calls as [[string, RequestInit], [string]]
  expect(first).toBe('/api/chats/a%20b')
  expect(request).toMatchObject({ method: 'PATCH', body: '{"title":"New"}' })
  expect(request.headers).toEqual({ Authorization: 'Bearer secret', 'Content-Type': 'application/json' })
  expect(second).toBe('/api/chats?limit=5')
})

test('a recording goes out as it is, and the browser says what it is', async () => {
  const recording = new Blob(['OggS'], { type: 'audio/ogg' })
  await call('POST /dictation', { body: recording })
  const [[, request]] = fetched.mock.calls as [[string, RequestInit]]
  expect(request).toMatchObject({ method: 'POST', body: recording, headers: {} })
})

test('an answer without content is undefined', async () => {
  fetched.mockResolvedValue(answer(null, 204))
  expect(await call('POST /chats/delete', { body: { ids: ['1'] } })).toBeUndefined()
})

test('a refusal carries the sentence, the kind and everything else the server said', async () => {
  fetched.mockResolvedValue(answer({ error: { kind: 'key_missing', message: 'Set it.', detail: 'x', connection_id: 'c' } }, 409))
  const problem = await call('GET /me').catch(error => error)
  expect(problem).toBeInstanceOf(ApiError)
  expect(problem).toMatchObject({ status: 409, kind: 'key_missing', message: 'Set it.', detail: 'x', extra: { connection_id: 'c' } })
  expect(sentence(problem)).toBe('Set it.')
})

test('a refused session is reported once and for all requests', async () => {
  const signedOut = vi.fn()
  authorize(() => 'old', signedOut)
  fetched.mockResolvedValue(answer({ error: { kind: 'signed_out', message: 'Sign in again.' } }, 401))
  await expect(call('GET /me')).rejects.toThrow('Sign in again.')
  expect(signedOut).toHaveBeenCalledOnce()
})

test('no answer at all says that Podium does not run', async () => {
  fetched.mockRejectedValue(new TypeError('Failed to fetch'))
  await expect(call('GET /me')).rejects.toMatchObject({ kind: 'offline', status: 0 })
})

test('a page from something in between is not shown as it is', async () => {
  fetched.mockResolvedValue(new Response('<html>502</html>', { status: 502 }))
  await expect(call('GET /me')).rejects.toMatchObject({ kind: 'http', message: 'Podium could not be reached (502).' })
})

test('a cancelled request stays a cancelled request', async () => {
  const aborter = new AbortController()
  aborter.abort()
  fetched.mockRejectedValue(new DOMException('stopped', 'AbortError'))
  await expect(open('GET /me', { signal: aborter.signal })).rejects.toThrow('stopped')
})

test('an unknown failure has a sentence, too', () => {
  expect(sentence(new Error('x is undefined'))).toMatch(/Reload it/)
})
