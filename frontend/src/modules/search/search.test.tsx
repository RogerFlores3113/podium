import { act, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { Found } from '../../api/schema'
import { chat } from '../../testing/chats'
import { someone } from '../../testing/people'
import { refusal } from '../../testing/server'
import { withWindow } from '../../testing/window'

const held = withWindow()
afterEach(() => void Reflect.deleteProperty(document, 'execCommand'))
const found = (more: Partial<Found> = {}): Found => ({ chats: [], messages: [], ...more })
const hit = { chat_id: '7', title: 'Bread', message_id: 'm1', snippet: 'the \x02dough\x03 rises', archived: false, updated_at: '2026-12-24T10:00:00Z' }
/** Whether a dialog was open each time the browser was asked to type something for the person. */
function whenWritten(): boolean[] {
  const isOpen: boolean[] = []
  document.execCommand = () => {
    isOpen.push(document.querySelector('dialog[open]') !== null)
    return false
  }
  return isOpen
}
const options = () => screen.getAllByRole('option').map(option => option.textContent)

test('before anything is typed there are the newest chats and what can be done', async () => {
  held.server.on('GET /chats', { pinned: [], chats: [chat('1')], more: false })
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  const dialog = screen.getByRole('dialog', { name: 'Search' })
  expect(within(within(dialog).getByRole('group', { name: 'Recent' })).getByText('Chat 1')).toBeTruthy()
  expect(within(within(dialog).getByRole('group', { name: 'Actions' })).getByText('New chat')).toBeTruthy()
  await user.keyboard('{Enter}')
  expect(location.pathname).toBe('/c/1')
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a message is found by its words, which are marked, and opens at its place', async () => {
  held.server.on('GET /search', found({ messages: [hit] }))
  held.server.on('GET /chats/{chat_id}', { chat: chat('7'), messages: [], run_id: null })
  const user = await held.visit('/')
  await user.click(screen.getByRole('button', { name: /^Search( ?(Ctrl|⌘).*)?$/ }))
  await user.keyboard('dough')
  expect((await screen.findByText('dough')).tagName).toBe('MARK')
  await user.keyboard('{Enter}')
  expect(location.pathname + location.search).toBe('/c/7?m=m1')
})

test('only the newest text counts, however slowly the server answers', async () => {
  const waiting: ((answer: Found) => void)[] = []
  held.server.on('GET /search', () => new Promise(resolve => void waiting.push(resolve)))
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('br')
  await vi.waitFor(() => expect(waiting).toHaveLength(1))
  await user.keyboard('ead')
  await vi.waitFor(() => expect(waiting).toHaveLength(2))
  await act(async () => waiting[1]!(found({ chats: [chat('new')] })))
  await act(async () => waiting[0]!(found({ chats: [chat('old')] })))
  expect(options()[0]).toContain('Chat new')
  expect(options().join()).not.toContain('Chat old')
})

test('a server that fails still leaves actions, settings and a new chat about the text', async () => {
  held.server.on('GET /search', () => refusal(500, 'internal', 'No'))
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('theme')
  expect(options().join()).toContain('Settings: Appearance')
  await user.click(screen.getByText('New chat about “theme”'))
  expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' }).value).toBe('theme')
})

test('a click with the key for a new tab held leaves the chat on the page where it is', async () => {
  const open = vi.spyOn(window, 'open').mockReturnValue(null)
  held.server.on('GET /chats', { pinned: [], chats: [chat('1')], more: false })
  const user = await held.visit('/')
  await user.keyboard('{Control>}k')
  await user.click(screen.getByRole('option', { name: /^Chat 1/ }))
  await user.keyboard('{/Control}')
  expect(open.mock.calls).toEqual([['/c/1', '_blank', 'noopener']])
  expect(location.pathname).toBe('/')
})

test('nothing found is said in a sentence', async () => {
  held.server.on('GET /search', found())
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('xyzzyx')
  expect(await screen.findByText('No chat has these words.')).toBeTruthy()
})

test('while search is switched off, neither its button nor its keys are there', async () => {
  const user = await held.visit('/', someone({ ui: { off: ['search'] } }))
  expect(screen.queryByRole('button', { name: /^Search( ?(Ctrl|⌘).*)?$/ })).toBeNull()
  await user.keyboard('{Control>}k{/Control}')
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a new chat about something leaves alone what was written there before', async () => {
  held.server.on('GET /search', found())
  const user = await held.visit('/')
  const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
  await user.type(box(), 'A long letter')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('bread')
  await user.click(screen.getByText('New chat about “bread”'))
  expect(box().value).toBe('A long letter\n\nbread')
})

test('a search that failed does not say that there is nothing', async () => {
  held.server.on('GET /search', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('xyzzyx')
  expect(await screen.findByText('Chats could not be searched. The disk is full.')).toBeTruthy()
  expect(screen.queryByText('No chat has these words.')).toBeNull()
})

test('Enter pressed before the answer is there opens what belongs to the text, not what was found before', async () => {
  const waiting: ((answer: Found) => void)[] = []
  held.server.on('GET /search', () => new Promise(resolve => void waiting.push(resolve)))
  held.server.on('GET /chats/{chat_id}', { chat: chat('new'), messages: [], run_id: null })
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('br')
  await vi.waitFor(() => expect(waiting).toHaveLength(1))
  await act(async () => waiting[0]!(found({ chats: [chat('old')] })))
  await user.keyboard('ead{Enter}')
  expect(location.pathname).toBe('/')
  await vi.waitFor(() => expect(waiting).toHaveLength(2))
  await act(async () => waiting[1]!(found({ chats: [chat('new')] })))
  await vi.waitFor(() => expect(location.pathname).toBe('/c/new'))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('the text for a new chat is written when the search window is gone, which would get it otherwise', async () => {
  held.server.on('GET /search', found())
  const user = await held.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('zebra')
  await screen.findByText('No chat has these words.')
  const isOpen = whenWritten()
  await user.keyboard('{ArrowUp}{Enter}')
  expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' }).value).toBe('zebra')
  expect(isOpen).toEqual([false])
})
