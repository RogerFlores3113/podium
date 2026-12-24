import { act, fireEvent, screen } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import type { Prompt } from '../../api/types'
import { refusal, settled } from '../../testing/server'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
const prompt = (name: string, content: string): Prompt => ({ id: name, name, content, created_at: '2026-12-24T10:00:00Z', updated_at: '2026-12-24T10:00:00Z' })
beforeEach(() => {
  window.server.on('GET /prompts', [prompt('letter', 'Write a letter.'), prompt('list', 'Make a list.'), prompt('long', 'Make it longer.')])
  vi.stubGlobal('requestAnimationFrame', (next: () => void) => setTimeout(next, 0))
})

const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
const chosen = () => screen.queryByRole('option', { selected: true })?.textContent
const list = () => screen.queryByRole('listbox', { name: 'Commands' })

test('arrow keys go through what a slash offers and round at the ends, and the text keeps the focus', async () => {
  const user = await window.visit('/')
  await user.type(box(), '/l')
  expect(chosen()).toMatch(/^\/letter/)
  await user.keyboard('{ArrowDown}')
  expect(chosen()).toMatch(/^\/list/)
  await user.keyboard('{ArrowUp}{ArrowUp}')
  expect(chosen()).toMatch(/^\/long/)
  await user.keyboard('{ArrowDown}')
  expect(chosen()).toMatch(/^\/letter/)
  expect(document.activeElement).toBe(box())
})

test('Tab takes the marked entry instead of leaving the message', async () => {
  const user = await window.visit('/')
  await user.type(box(), '/l{ArrowDown}')
  await user.tab()
  expect(box().value).toBe('Make a list.')
  expect(document.activeElement).toBe(box())
  expect(list()).toBeNull()
})

test('writing out a whole name and going on takes its entry too', async () => {
  const user = await window.visit('/')
  await user.type(box(), '/letter to my landlord')
  expect(box().value).toBe('Write a letter. to my landlord')
  expect(list()).toBeNull()
})

test('Escape closes only the list: the text stays, and a reply goes on', async () => {
  const talk = new Talk(window.server)
  window.server.on('POST /runs/{run_id}/stop', null)
  const user = await window.visit('/')
  await user.type(box(), 'One{Enter}')
  await talk.says(words('A long'))
  await user.type(box(), '/l')
  await user.keyboard('{Escape}')
  expect([list(), box().value]).toEqual([null, '/l'])
  expect(window.server.to('POST /runs/{run_id}/stop')).toEqual([])
  await user.keyboard('{Escape}')
  expect(window.server.to('POST /runs/{run_id}/stop')).toHaveLength(1)
})

test('an entry is taken with a click', async () => {
  const user = await window.visit('/')
  await user.type(box(), '/l')
  await user.click(screen.getByRole('option', { name: /^\/list/ }))
  expect([box().value, document.activeElement === box()]).toEqual(['Make a list.', true])
})

test('Enter sends nothing while the list is still being looked up', async () => {
  let answer = (_prompts: Prompt[]) => {}
  window.server.on('GET /prompts', () => new Promise(resolve => (answer = resolve)))
  const user = await window.visit('/')
  await user.type(box(), '/l{Enter}')
  expect([box().value, location.pathname]).toEqual(['/l', '/'])
  await act(async () => {
    answer([prompt('letter', 'Write a letter.')])
    await settled()
  })
  expect(chosen()).toMatch(/^\/letter/)
})

test('one source that fails does not take the others away', async () => {
  window.server.on('GET /skills', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/')
  await user.type(box(), '/le')
  expect(screen.getAllByRole('option')).toHaveLength(1)
})

test('a slash inside of a text offers nothing, and neither does a name nobody has', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'this /l')
  expect(list()).toBeNull()
  await user.clear(box())
  await user.type(box(), '/l')
  expect(list()).toBeTruthy()
  await user.type(box(), 'xyz')
  expect(list()).toBeNull()
  fireEvent.input(box(), { target: { value: '/l now' } })
  await act(settled)
  expect(list()).toBeNull()
})
