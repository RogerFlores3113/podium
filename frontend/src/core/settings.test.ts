import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { signInAs, someone } from '../testing/people'
import { me } from './me'
import { changeSettings, settings, ui, useUi } from './settings'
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
