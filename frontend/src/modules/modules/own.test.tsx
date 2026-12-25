import { readFileSync } from 'node:fs'
import { screen, waitFor } from '@testing-library/react'
import type { createElement } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { slot } from '../../core/registry'
import { chat, message } from '../../testing/chats'
import { someone } from '../../testing/people'
import { withWindow } from '../../testing/window'
import { loadScript } from './script'

vi.mock('./script', () => ({ loadScript: vi.fn() }))

const held = withWindow()
const load = vi.mocked(loadScript)
afterEach(() => void load.mockReset())

const folder = (...names: string[]) =>
  held.server.on('GET /modules', { folder: '/home/me/podium/modules', modules: names.map(name => ({ name, version: '7' })) })
const garden = (more: object = {}) => ({ name: 'Garden', about: 'Looks after plants.', fills: { sidebarRow: [{ name: 'Plants', to: '/plants' }] }, ...more })
const row = () => screen.queryByRole('link', { name: 'Plants' })
const has = (...own: string[]) => someone({ ui: { own } })

test('a file from the folder runs only once it is switched on, and is gone when it is off again', async () => {
  folder('garden')
  const stop = vi.fn()
  load.mockResolvedValue({ default: () => garden({ start: () => stop }) })
  const user = await held.visit('/settings/modules')
  expect(await screen.findByText('/home/me/podium/modules')).toBeTruthy()
  const file = await screen.findByRole('switch', { name: 'garden.js' })
  expect(load).not.toHaveBeenCalled()
  await user.click(file)
  expect(await screen.findByRole('switch', { name: 'Garden' })).toBeTruthy()
  expect(screen.getByText('Looks after plants.')).toBeTruthy()
  expect(load.mock.calls).toEqual([['/api/modules/garden.js?v=7&key=key']])
  expect(held.server.to('PATCH /settings')[0]!.body).toEqual({ ui: { own: ['garden'] } })
  expect(row()).toBeTruthy()
  await user.click(screen.getByRole('switch', { name: 'Garden' }))
  await waitFor(() => expect(row()).toBeNull())
  expect(stop).toHaveBeenCalledOnce()
})

test('one that is on is there from the start, whether it is a function or not', async () => {
  folder('garden')
  load.mockResolvedValue({ default: garden() })
  await held.visit('/settings', has('garden'))
  await waitFor(() => expect(row()).toBeTruthy())
})

test.each([
  ['a mistake while it is read', () => Promise.reject(new SyntaxError("Unexpected token ')'")), "Unexpected token ')'"],
  ['a file that cannot be loaded', () => Promise.reject(new TypeError('Failed to fetch http://127.0.0.1/api/modules/garden.js?key=secret')), 'The file could not be read, or it imports another one that is not there.'],
  ['nothing that is a module', () => Promise.resolve({}), 'It has to give back an object with "fills".'],
  ['a place that is filled wrongly', () => Promise.resolve({ default: garden({ fills: { sidebarRow: { name: 'Plants' } } }) }), '"sidebarRow" has to be a list of objects.'],
])('%s is told beside its switch', async (_, answer, words) => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  folder('garden')
  load.mockImplementation(answer)
  const user = await held.visit('/settings/modules', has('garden'))
  expect(await screen.findByText(words)).toBeTruthy()
  await user.click(screen.getByRole('switch', { name: 'garden.js' }))
  await waitFor(() => expect(screen.queryByText(words)).toBeNull())
})

test('what a function of it throws is told there too, and stops nothing', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  folder('garden')
  const broken = () => { throw new Error('no water') }
  load.mockResolvedValue({ default: garden({ start: broken, fills: { finder: [{ name: 'Plants', find: () => Promise.reject(new Error('no soil')) }], sidebarRow: [{ name: 'Plants', to: '/plants' }] } }) })
  await held.visit('/settings/modules', has('garden'))
  expect(await screen.findByText('no water')).toBeTruthy()
  expect(row()).toBeTruthy()
  const finder = slot('finder').find(({ name }) => name === 'Plants')!
  await expect(finder.find('x')).resolves.toBeUndefined()
  expect(await screen.findByText('no soil')).toBeTruthy()
})

test('what breaks where it is shown is told there too, and the rest of the window stays', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  folder('garden')
  const Leaves = () => { throw new Error('no leaves') }
  load.mockResolvedValue({ default: ({ h }: { h: typeof createElement }) => garden({ fills: { page: [{ path: '/plants', view: () => h(Leaves) }], sidebarRow: [{ name: 'Plants', to: '/plants' }] } }) })
  const user = await held.visit('/', has('garden'))
  await user.click(await screen.findByRole('link', { name: 'Plants' }))
  expect(await screen.findByText('This page could not be shown.')).toBeTruthy()
  await user.click(screen.getByRole('link', { name: /^Settings/ }))
  await user.click(await screen.findByRole('link', { name: 'Modules' }))
  expect(await screen.findByText('no leaves')).toBeTruthy()
})

test('one that is switched off while it loads does not come after all', async () => {
  folder('garden')
  let arrive: (script: object) => void
  load.mockReturnValue(new Promise(done => (arrive = done)))
  const user = await held.visit('/settings/modules', has('garden'))
  await waitFor(() => expect(load).toHaveBeenCalled())
  await user.click(await screen.findByRole('switch', { name: 'garden.js' }))
  arrive!({ default: garden() })
  await new Promise(done => setTimeout(done))
  expect(row()).toBeNull()
})

test('where Podium allows none, nothing of it is shown or loaded', async () => {
  await held.visit('/settings/modules', someone({ ui: { own: ['garden'] } }, { abilities: { connections: true, mcp_programs: false, modules: false } }))
  await screen.findByRole('switch', { name: 'Memory' })
  expect(screen.queryByRole('heading', { name: 'Your own' })).toBeNull()
  expect(held.server.to('GET /modules')).toEqual([])
  expect(load).not.toHaveBeenCalled()
})

test('the example in the docs works', async () => {
  folder('word-count')
  load.mockImplementation(() => import(/* @vite-ignore */ `data:text/javascript,${encodeURIComponent(readFileSync('../docs/examples/word-count.js', 'utf8'))}`))
  const text = (words: string) => ({ parts: [{ type: 'text' as const, text: words, step: 0 }] })
  const messages = [message('q', null, text('Hi there')), message('r', 'q', text('Hello to you'))]
  held.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'r' }), messages, run_id: null })
  await held.visit('/c/c1', has('word-count'))
  expect(await screen.findByText('3 words')).toBeTruthy()
  slot('command').find(({ id }) => id === 'countWords')!.run()
  expect(await screen.findByText('5 words in 2 messages')).toBeTruthy()
})
