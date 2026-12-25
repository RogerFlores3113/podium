import { act, fireEvent, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { NARROW, openPanel } from '../../core/layout'
import { fileOut } from '../../testing/files'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
afterEach(() => void vi.unstubAllGlobals())

function select(element: Element, from: number, to: number) {
  const text = element.firstChild!
  const range = document.createRange()
  range.setStart(text, from)
  range.setEnd(text, to)
  range.getBoundingClientRect = () => new DOMRect(10, 10, 50, 20)
  getSelection()!.removeAllRanges()
  getSelection()!.addRange(range)
}

async function letGo() {
  fireEvent.pointerUp(document.body)
  await act(async () => new Promise(done => setTimeout(done, 5)))
}

async function withReply() {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Tell me{Enter}')
  await talk.ends([words('Sow the beans in May, not before.')])
  return { talk, user, reply: await screen.findByText(/Sow the beans/) }
}

test('a selected sentence goes along with the next message', async () => {
  const { talk, user, reply } = await withReply()
  select(reply, 0, 20)
  await letGo()
  await user.click(screen.getByRole('button', { name: 'Quote' }))
  expect(screen.queryByRole('button', { name: 'Quote' })).toBeNull()
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Why?{Enter}')
  expect(talk.asked.message!.parts).toEqual([
    { type: 'quote', text: 'Sow the beans in May', message_id: null },
    { type: 'text', text: 'Why?', step: 0 },
  ])
})

test('in a narrow window the panel makes room for the message that the words go into', async () => {
  const { user } = await withReply()
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { matches: media === NARROW }))
  window.server.on('GET /files/{file_id}', fileOut({ name: 'beans.txt', kind: 'text' })).on('GET /files/{file_id}/text', { text: 'Water the beans in the morning.', pages: null })
  act(() => openPanel('file', 'f1'))
  select(await screen.findByText(/Water the beans/), 0, 15)
  await letGo()
  await user.click(screen.getByRole('button', { name: 'Quote' }))
  expect(screen.queryByRole('complementary')).toBeNull()
  expect(screen.getByRole('list', { name: 'Goes along with the message' }).textContent).toContain('Water the beans')
  expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Message' }))
})

test('the button leaves with the selection', async () => {
  const { reply } = await withReply()
  select(reply, 0, 9)
  await letGo()
  expect(screen.getByRole('button', { name: 'Quote' })).toBeTruthy()
  act(() => {
    getSelection()!.removeAllRanges()
    document.dispatchEvent(new Event('selectionchange'))
  })
  expect(screen.queryByRole('button', { name: 'Quote' })).toBeNull()
})

test('what is selected elsewhere, or nothing but spaces, is not offered', async () => {
  const { reply } = await withReply()
  select(screen.getByRole('link', { name: /^Settings/ }).firstElementChild!, 0, 4)
  await letGo()
  expect(screen.queryByRole('button', { name: 'Quote' })).toBeNull()
  select(reply, 3, 4)
  await letGo()
  expect(screen.queryByRole('button', { name: 'Quote' })).toBeNull()
})
