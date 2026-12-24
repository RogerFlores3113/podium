import { act, fireEvent, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()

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
