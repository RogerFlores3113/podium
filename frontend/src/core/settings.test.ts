import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { signInAs, someone } from '../testing/people'
import { me } from './me'
import { changeSettings, renewSettings, settings, ui, useUi } from './settings'
import { toasts } from './toasts'

const fetched = vi.fn<typeof fetch>()
beforeEach(() => {
  signInAs()
  vi.stubGlobal('fetch', fetched.mockReset())
})
afterEach(() => {
  vi.unstubAllGlobals()
  me.set(null)
})

const saves = (changes: object) => new Response(JSON.stringify(someone(changes).settings))
const knows = (changes: object) => new Response(JSON.stringify(someone(changes)))

test('a change is shown at once and only what changed is sent', async () => {
  fetched.mockResolvedValue(saves({ about: 'Cook' }))
  const saving = changeSettings({ about: 'Cook' })
  expect(settings()?.about).toBe('Cook')
  await saving
  expect(fetched.mock.calls[0]![1]!.body).toBe('{"about":"Cook"}')
  expect(settings()?.about).toBe('Cook')
})

test('a change that cannot be saved is taken back, with the reason', async () => {
  fetched.mockResolvedValue(new Response(JSON.stringify({ error: { kind: 'invalid', message: 'Too long.' } }), { status: 422 }))
  await changeSettings({ about: 'x' })
  expect(settings()?.about).toBe('')
  expect(toasts.get().at(-1)).toMatchObject({ text: 'Too long.', bad: true })
})

test('an older answer does not overwrite a newer choice', async () => {
  const first = Promise.withResolvers<Response>()
  fetched.mockReturnValueOnce(first.promise).mockResolvedValueOnce(saves({ about: 'two' }))
  const one = changeSettings({ about: 'one' })
  const two = changeSettings({ about: 'two' })
  first.resolve(saves({ about: 'one' }))
  await one
  expect(settings()?.about).toBe('two')
  await two
  expect(settings()?.about).toBe('two')
})

test('what the server changed by itself is taken over', async () => {
  fetched.mockResolvedValue(knows({ about: 'Cook' }))
  await renewSettings()
  expect(settings()?.about).toBe('Cook')
})

test('a choice made in the meantime wins over what the server knew before it', async () => {
  const known = Promise.withResolvers<Response>()
  fetched.mockReturnValueOnce(known.promise).mockResolvedValueOnce(saves({ about: 'new' }))
  const renewal = renewSettings()
  const saving = changeSettings({ about: 'new' })
  known.resolve(knows({ about: 'old' }))
  await renewal
  expect(settings()?.about).toBe('new')
  await saving
  expect(settings()?.about).toBe('new')
})

test('without an answer the settings stay as they are', async () => {
  fetched.mockResolvedValue(new Response('{}', { status: 500 }))
  await renewSettings()
  expect([settings()?.about, toasts.get()]).toEqual(['', []])
})

test('settings of the interface have a default, and null goes back to it', async () => {
  fetched.mockImplementation(async (_, request) => saves({ ui: JSON.parse(String(request!.body)).ui }))
  const { result } = renderHook(() => useUi('theme', 'podium'))
  expect(result.current[0]).toBe('podium')
  act(() => result.current[1]('ocean'))
  expect(result.current[0]).toBe('ocean')
  expect(ui('theme', 'podium')).toBe('ocean')
  act(() => result.current[1](null))
  expect(result.current[0]).toBe('podium')
})

test('another window hears of a change once it is saved, and takes over what this one hears', async () => {
  const heard: unknown[] = []
  const other = new BroadcastChannel('podium')
  other.addEventListener('message', ({ data }) => heard.push(data))
  fetched.mockResolvedValueOnce(saves({ about: 'Cook' })).mockResolvedValueOnce(knows({ about: 'Baker' }))
  await changeSettings({ about: 'Cook' })
  await vi.waitFor(() => expect(heard).toEqual([{ settings: true }]))
  other.postMessage({ settings: true })
  await vi.waitFor(() => expect(settings()?.about).toBe('Baker'))
  expect(heard).toHaveLength(1) // else two windows would go on telling each other
  other.close()
})

test('news of settings mean nothing where nobody is signed in', async () => {
  me.set(null)
  const other = new BroadcastChannel('podium')
  other.postMessage({ settings: true })
  await new Promise(done => setTimeout(done, 50))
  expect(fetched).not.toHaveBeenCalled()
  other.close()
})
