import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Link, match, navigate, usePath, useQueryValue } from './router'

test('a pattern gives back the parts of an address by name', () => {
  expect(match('/projects/:id', '/projects/a%20b')).toEqual({ id: 'a b' })
  expect(match('/projects/:id', '/projects/7/')).toEqual({ id: '7' })
  expect(match('/', '/')).toEqual({})
})

test('an address that is longer, shorter or empty in a named place does not match', () => {
  expect(match('/projects/:id', '/projects')).toBeNull()
  expect(match('/projects/:id', '/projects/')).toBeNull()
  expect(match('/projects/:id', '/projects/7/files')).toBeNull()
  expect(match('/files', '/filesystem')).toBeNull()
})

test('going somewhere updates what is shown, and going back does, too', async () => {
  const { result } = renderHook(() => [usePath(), useQueryValue('at')])
  act(() => navigate('/c/1?at=m'))
  expect(result.current).toEqual(['/c/1', 'm'])
  await act(async () => {
    history.back()
    await new Promise(resolve => window.addEventListener('popstate', resolve, { once: true }))
  })
  expect(result.current).toEqual(['/', null])
})

test('replacing leaves no step to go back to', () => {
  const steps = history.length
  act(() => navigate('/c/2', { replace: true }))
  expect(location.pathname).toBe('/c/2')
  expect(history.length).toBe(steps)
})

test('a plain click stays in the window, a click with a key held is left to the browser', () => {
  render(<Link to="/files">Files</Link>)
  const link = screen.getByRole('link')
  expect(fireEvent.click(link, { metaKey: true })).toBe(true)
  expect(location.pathname).toBe('/')
  expect(fireEvent.click(link)).toBe(false)
  expect(location.pathname).toBe('/files')
})

test('an address that was cut in the middle of a letter is shown as it is, not as an empty window', () => {
  expect(match('/c/:id', '/c/%E0%A4%A')).toEqual({ id: '%E0%A4%A' })
})
