import { act, render, renderHook, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { changed, dataOf, forgetEverything, knownData, setData, useData, useEach } from './data'

const answers = vi.fn<(path: string) => unknown>()
beforeEach(() => {
  forgetEverything()
  answers.mockReset()
  vi.stubGlobal('fetch', async (url: string) => {
    const body = answers(url)
    return body instanceof Error
      ? new Response(JSON.stringify({ error: { kind: 'crash', message: body.message } }), { status: 500 })
      : new Response(JSON.stringify(body))
  })
})
afterEach(() => vi.unstubAllGlobals())

test('two components that need the same thing ask for it once', async () => {
  answers.mockReturnValue([{ id: 'r' }])
  const One = () => <p>{useData('GET /runs').data?.length ?? 'nothing'}</p>
  render(<><One /><One /></>)
  expect(screen.getAllByText('nothing')).toHaveLength(2)
  await waitFor(() => expect(screen.getAllByText('1')).toHaveLength(2))
  expect(answers).toHaveBeenCalledOnce()
})

test('a change asks again and keeps showing the old answer meanwhile', async () => {
  answers.mockReturnValueOnce([1]).mockReturnValueOnce([1, 2])
  const { result } = renderHook(() => useData('GET /runs'))
  await waitFor(() => expect(result.current.data).toEqual([1]))
  act(() => changed('/runs'))
  expect(result.current).toMatchObject({ data: [1], loading: true })
  await waitFor(() => expect(result.current.data).toEqual([1, 2]))
})

test('a change under a path reaches what is below it, and nothing else', async () => {
  answers.mockReturnValue({ chats: [] })
  await Promise.all([dataOf('GET /chats/{chat_id}', { chat_id: 'a' }), dataOf('GET /connections')])
  const { result } = renderHook(() => [useData('GET /chats/{chat_id}', { chat_id: 'a' }), useData('GET /connections')])
  await waitFor(() => expect(result.current[0]!.loading).toBe(false))
  answers.mockClear()
  act(() => changed('/chats'))
  await waitFor(() => expect(answers.mock.calls).toEqual([['/api/chats/a']]))
})

test('a failure says why and keeps the last answer', async () => {
  answers.mockReturnValueOnce([1]).mockReturnValueOnce(new Error('It broke.'))
  const { result } = renderHook(() => useData('GET /runs'))
  await waitFor(() => expect(result.current.data).toEqual([1]))
  act(() => result.current.again())
  await waitFor(() => expect(result.current.error?.message).toBe('It broke.'))
  expect(result.current.data).toEqual([1])
})

test('an unchanged answer keeps its identity, so nothing is drawn again', async () => {
  answers.mockImplementation(() => [{ id: 'r' }])
  const { result } = renderHook(() => useData('GET /runs'))
  await waitFor(() => expect(result.current.data).toBeDefined())
  const before = result.current.data
  act(() => changed('/runs'))
  await waitFor(() => expect(answers).toHaveBeenCalledTimes(2))
  await waitFor(() => expect(result.current.loading).toBe(false))
  expect(result.current.data).toBe(before)
})

test('without values nothing is asked', () => {
  const { result } = renderHook(() => useData('GET /chats/{chat_id}', null))
  expect(result.current).toMatchObject({ data: undefined, loading: false, error: null })
  expect(answers).not.toHaveBeenCalled()
})

test('an answer can be changed before the server confirms it', async () => {
  answers.mockReturnValue([1])
  setData('GET /runs', undefined, () => [])
  expect(knownData('GET /runs')).toBeUndefined()
  await dataOf('GET /runs')
  setData('GET /runs', undefined, () => [])
  expect(knownData('GET /runs')).toEqual([])
})

test('asking outside of a component throws what went wrong', async () => {
  answers.mockReturnValue(new Error('It broke.'))
  await expect(dataOf('GET /runs')).rejects.toThrow('It broke.')
})

test('asking outside of a component waits for the question that is already on its way', async () => {
  answers.mockReturnValue([1])
  renderHook(() => useData('GET /runs'))
  expect(await dataOf('GET /runs')).toEqual([1])
  expect(answers).toHaveBeenCalledOnce()
})

test('asking outside of a component gives what is true after a change, not what was known before', async () => {
  answers.mockReturnValueOnce([1]).mockReturnValueOnce([1, 2]).mockReturnValueOnce([1, 2, 3])
  await dataOf('GET /runs')
  changed('/runs')
  expect(await dataOf('GET /runs')).toEqual([1, 2])
  expect(await dataOf('GET /runs')).toEqual([1, 2])
  renderHook(() => useData('GET /runs')) // now the change is asked for at once
  act(() => changed('/runs'))
  expect(await act(() => dataOf('GET /runs'))).toEqual([1, 2, 3])
  expect(answers).toHaveBeenCalledTimes(3)
})

test('an answer that was on its way when something changed is not taken for the new one', async () => {
  const late = Promise.withResolvers<Response>()
  vi.stubGlobal('fetch', vi.fn().mockReturnValueOnce(late.promise).mockResolvedValueOnce(new Response('["new"]')))
  const asked = dataOf('GET /runs')
  changed('/runs')
  late.resolve(new Response('["old"]'))
  expect(await asked).toEqual(['new'])
  expect(knownData('GET /runs')).toEqual(['new'])
})

test('a late answer to an earlier question is dropped', async () => {
  const late = Promise.withResolvers<Response>()
  const fetched = vi.fn().mockReturnValueOnce(late.promise).mockResolvedValueOnce(new Response('["new"]'))
  vi.stubGlobal('fetch', fetched)
  const { result } = renderHook(() => useData('GET /runs'))
  await waitFor(() => expect(fetched).toHaveBeenCalledOnce())
  act(() => result.current.again())
  await waitFor(() => expect(result.current.data).toEqual(['new']))
  await act(async () => late.resolve(new Response('["old"]')))
  expect(result.current.data).toEqual(['new'])
})

test('several pages of a list are shown together, and a change asks for all of them again', async () => {
  answers.mockImplementation(path => ({ path }))
  const pages = [{ before: '1' }, { before: '2' }]
  const { result, rerender } = renderHook(({ some }) => useEach('GET /chats', some), { initialProps: { some: pages } })
  await waitFor(() => expect(result.current.every(page => page.data)).toBe(true))
  expect(result.current).toHaveLength(2)
  answers.mockImplementation(path => ({ path, again: true }))
  act(() => changed('/chats'))
  await waitFor(() => expect(result.current).toMatchObject([{ data: { again: true } }, { data: { again: true } }]))
  rerender({ some: [] })
  expect(result.current).toEqual([])
})
