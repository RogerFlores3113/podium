import { act, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Memory } from '../../api/types'
import { dismiss, toasts } from '../../core/toasts'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const memory = (id: string, content: string, more: Partial<Memory> = {}): Memory => ({
  id,
  category: 'fact',
  content,
  waiting: false,
  origin: '',
  chat_id: null,
  edited: false,
  created_at: '2026-12-24T10:00:00Z',
  updated_at: '2026-12-24T10:00:00Z',
  ...more,
})
const listed = () => within(screen.getByRole('list', { name: 'Memories' })).getAllByRole('listitem').map(item => item.querySelector('.plain-words')!.textContent)

test('what is remembered can be searched, and one is changed in place', async () => {
  const all = Array.from({ length: 9 }, (_, index) => memory(`m${index}`, `Has read book ${index}`))
  window.server.on('GET /memories', [memory('cat', 'Has a cat called Miso'), ...all])
  window.server.on('PATCH /memories/{memory_id}', ({ body }) => memory('cat', body.content))
  const user = await window.visit('/settings/memory')
  await user.type(await screen.findByLabelText('Search memories'), 'miso cat')
  expect(listed()).toEqual(['Has a cat called Miso'])
  await user.click(screen.getByRole('button', { name: 'Memory' }))
  await user.click(screen.getByRole('menuitem', { name: 'Edit' }))
  await user.type(screen.getByLabelText('What to remember'), ' and a dog')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(window.server.to('PATCH /memories/{memory_id}')[0]!.body).toEqual({ content: 'Has a cat called Miso and a dog' })
  await user.clear(screen.getByLabelText('Search memories'))
  await user.type(screen.getByLabelText('Search memories'), 'zebra')
  expect(screen.getByText('Nothing with these words.')).toBeTruthy()
})

test('a deleted memory leaves the list at once, comes back with Undo, and is gone from the server only later', async () => {
  window.server.on('GET /memories', [memory('a', 'Likes tea')]).on('DELETE /memories/{memory_id}', null)
  const user = await window.visit('/settings/memory')
  const remove = async () => {
    await user.click(await screen.findByRole('button', { name: 'Memory' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
  }
  await remove()
  expect(screen.queryByText('Likes tea')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  expect(screen.getByText('Likes tea')).toBeTruthy()
  await remove()
  expect(window.server.to('DELETE /memories/{memory_id}')).toEqual([])
  await act(async () => {
    dismiss(toasts.get()[0]!.id)
    await settled()
  })
  expect(window.server.to('DELETE /memories/{memory_id}')).toHaveLength(1)
})

test('a memory the server does not take keeps the window open and says why', async () => {
  window.server.on('POST /memories', () => refusal(422, 'invalid', 'A memory is a sentence or two.'))
  const user = await window.visit('/settings/memory')
  await user.click(await screen.findByRole('button', { name: 'Add' }))
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Save' }).disabled).toBe(true)
  await user.type(screen.getByLabelText('What to remember'), 'Very long')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('A memory is a sentence or two.')).toBeTruthy()
})

test('what another app wrote waits until it is accepted', async () => {
  window.server.on('GET /memories', [memory('w', 'Moved to Lisbon', { waiting: true, origin: 'Claude Code' })])
  window.server.on('PATCH /memories/{memory_id}', memory('w', 'Moved to Lisbon'))
  const user = await window.visit('/settings/memory')
  const waiting = await screen.findByRole('list', { name: 'Waiting for you' })
  expect(within(waiting).getByText(/From Claude Code/)).toBeTruthy()
  await user.click(within(waiting).getByRole('button', { name: 'Keep' }))
  expect(window.server.to('PATCH /memories/{memory_id}')[0]!.body).toEqual({ waiting: false })
})

test('all of them are deleted only after a question', async () => {
  window.server.on('GET /memories', [memory('a', 'One'), memory('b', 'Two')]).on('DELETE /memories', null)
  const user = await window.visit('/settings/memory')
  await user.click(await screen.findByRole('button', { name: 'Delete all memories' }))
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(window.server.to('DELETE /memories')).toEqual([])
  await user.click(screen.getByRole('button', { name: 'Delete all memories' }))
  await user.click(screen.getByRole('button', { name: 'Delete all' }))
  expect(window.server.to('DELETE /memories')).toHaveLength(1)
})

test('learning from chats is offered only while memory is on', async () => {
  const user = await window.visit('/settings/memory', someone({ memory: true }))
  expect(await screen.findByRole('switch', { name: 'Learn from finished chats' })).toBeTruthy()
  await user.click(screen.getByRole('switch', { name: 'Remember things about me' }))
  expect(screen.queryByRole('switch', { name: 'Learn from finished chats' })).toBeNull()
  expect(window.server.to('PATCH /settings')[0]!.body).toEqual({ memory: false })
})

test('the search stays as long as there are words in it, however few memories are left', async () => {
  const all = Array.from({ length: 9 }, (_, index) => memory(`m${index}`, `Has read book ${index}`))
  window.server.on('GET /memories', all).on('DELETE /memories/{memory_id}', null)
  const user = await window.visit('/settings/memory')
  await user.type(await screen.findByLabelText('Search memories'), 'book 3')
  await user.click(screen.getByRole('button', { name: 'Memory' }))
  await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
  expect(screen.getByText('Nothing with these words.')).toBeTruthy()
  await user.clear(screen.getByLabelText('Search memories'))
  expect(listed()).toHaveLength(8)
})

test('a memory that was written is not closed by accident', async () => {
  const user = await window.visit('/settings/memory')
  await user.click(await screen.findByRole('button', { name: 'Add' }))
  await user.type(screen.getByLabelText('What to remember'), 'Likes tea')
  await user.keyboard('{Escape}')
  await user.click(within(await screen.findByRole('dialog', { name: 'Close without saving?' })).getByRole('button', { name: 'Cancel' }))
  expect(screen.getByLabelText<HTMLTextAreaElement>('What to remember').value).toBe('Likes tea')
})

test('those that wait are counted when all are deleted, because they go too', async () => {
  window.server.on('GET /memories', [memory('a', 'One'), memory('b', 'Two'), memory('w', 'Three', { waiting: true })])
  const user = await window.visit('/settings/memory')
  await user.click(await screen.findByRole('button', { name: 'Delete all memories' }))
  expect(screen.getByText('3 memories will be gone for good. Chats stay as they are.')).toBeTruthy()
})
