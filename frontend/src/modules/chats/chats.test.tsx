import { act, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { chatOf } from '../../chat/open'
import { chat, message } from '../../testing/chats'
import { settled, type Asked } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const rows = () => within(screen.getByRole('list', { name: 'Chats' })).getAllByRole('link').map(link => link.textContent)

/** Three chats on two pages. The server knows which of them are archived. */
function pages() {
  const all = ['new', 'old', 'older'].map((id, index) => chat(id, { updated_at: `2026-12-2${4 - index}T10:00:00Z` }))
  const gone = new Set<string>()
  window.server
    .on('GET /chats', ({ path }: Asked) => {
      const query = new URLSearchParams(path.split('?')[1])
      const here = all.filter(({ id }) => gone.has(id) === (query.get('archived') === 'true'))
      return query.has('before')
        ? { pinned: [], chats: here.filter(({ updated_at }) => updated_at < query.get('before')!), more: false }
        : { pinned: [], chats: here.slice(0, 1), more: here.length > 1 }
    })
    .on('POST /chats/change', ({ body }: Asked) => {
      for (const id of body.ids) if (body.archived) gone.add(id)
      else gone.delete(id)
      return null
    })
}

test('older chats are shown on request, and one that is archived leaves the list, wherever it stands', async () => {
  pages()
  const user = await window.visit('/chats')
  expect(rows()).toEqual(['Chat new'])
  await user.click(button('Show older chats'))
  expect(rows()).toEqual(['Chat new', 'Chat old', 'Chat older'])
  await user.click(screen.getByRole('checkbox', { name: 'Select Chat old' }))
  await user.click(button('Archive'))
  await act(settled)
  expect(rows()).toEqual(['Chat new', 'Chat older'])
  await user.click(button('Undo'))
  await act(settled)
  expect(rows()).toEqual(['Chat new', 'Chat old', 'Chat older'])
})

test('the sidebar can be brought back on the page of all chats', async () => {
  const user = await window.visit('/chats')
  await user.click(button('Hide sidebar'))
  await user.click(button('Show sidebar'))
  expect(button('Hide sidebar')).toBeTruthy()
})

test('a chat that was moved back from the archive offers the archive again', async () => {
  let archived = true
  const now = () => chat('c1', { leaf_id: 'q1', archived_at: archived ? '2026-12-24T10:00:00Z' : null })
  window.server
    .on('GET /chats/{chat_id}', () => ({ chat: now(), messages: [message('q1', null)], run_id: null }))
    .on('POST /chats/change', ({ body }: Asked) => ((archived = body.archived), null))
  const user = await window.visit('/c/c1')
  await user.click(button('Chat'))
  await user.click(screen.getByRole('menuitem', { name: 'Move back from the archive' }))
  await act(settled)
  expect(chatOf('c1').state.get().chat!.archived_at).toBeNull()
  await user.click(button('Chat'))
  expect(screen.getByRole('menuitem', { name: 'Archive' })).toBeTruthy()
})

test('a deleted chat is gone at once, and is deleted when nobody takes that back', async () => {
  window.server.on('GET /chats', { pinned: [], chats: [chat('a'), chat('b')], more: false }).on('POST /chats/delete', null)
  const user = await window.visit('/chats')
  await user.click(within(screen.getByRole('list', { name: 'Chats' })).getByRole('button', { name: 'Menu of Chat a' }))
  await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
  expect(rows()).toEqual(['Chat b'])
  expect(window.server.to('POST /chats/delete')).toEqual([])
  await user.click(button('Undo'))
  expect(rows()).toEqual(['Chat a', 'Chat b'])
})

test('only a reply to a question can be tried again, not one that an imported chat begins with', async () => {
  const messages = [message('a1', null), message('q1', 'a1'), message('a2', 'q1')]
  window.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'a2' }), messages, run_id: null })
  await window.visit('/c/c1')
  const [greeting, , reply] = screen.getAllByRole('article')
  expect(within(greeting!).queryByRole('button', { name: 'Try again' })).toBeNull()
  expect(within(reply!).getByRole('button', { name: 'Try again' })).toBeTruthy()
})
