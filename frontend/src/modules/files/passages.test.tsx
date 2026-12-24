import { act, screen, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import type { ToolPart } from '../../api/types'
import { panel } from '../../core/layout'
import { chat, message } from '../../testing/chats'
import { fileOut } from '../../testing/files'
import { withWindow } from '../../testing/window'

const window = withWindow()
afterEach(() => act(() => panel.set(null)))

/** A chat in which a model has searched the files, with what it found opened. */
async function searched(more: Partial<ToolPart>) {
  const part: ToolPart = {
    type: 'tool',
    id: 't1',
    name: 'search_files',
    title: 'Search files',
    server: null,
    input: { query: 'beans' },
    status: 'done',
    can_allow_always: true,
    why: '',
    progress: null,
    output: 'Nothing in the files fits.',
    data: null,
    files: [],
    sources: [],
    ms: 100,
    step: 0,
    ...more,
  }
  window.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'a1' }), messages: [message('q1', null), message('a1', 'q1', { parts: [part] })], run_id: null })
  const user = await window.visit('/c/c1')
  await user.click(await screen.findByRole('button', { name: /^Searched files/ }))
  return user
}

test('what a search in the files found is shown with its file and page, and the file opens', async () => {
  window.server.on('GET /files/{file_id}', fileOut({ id: 'f2', name: 'garden.pdf' }))
  const user = await searched({
    data: {
      passages: [
        { file_id: 'f2', file_name: 'garden.pdf', page: 3, text: 'Beans go out in May.' },
        { file_id: 'f3', file_name: 'notes.txt', page: null, text: 'Buy beans.' },
      ],
    },
  })
  const found = screen.getByRole('button', { name: 'garden.pdf' }).closest('ol')!
  expect(within(found).getAllByRole('listitem').map(item => item.textContent)).toEqual(['garden.pdf Page 3Beans go out in May.', 'notes.txtBuy beans.'])
  await user.click(screen.getByRole('button', { name: 'garden.pdf' }))
  expect(panel.get()).toMatchObject({ id: 'file', value: 'f2' })
})

test('a search that found nothing says so in the words of the tool', async () => {
  await searched({ data: { passages: [] } })
  expect(screen.getByText('Nothing in the files fits.')).toBeTruthy()
})
