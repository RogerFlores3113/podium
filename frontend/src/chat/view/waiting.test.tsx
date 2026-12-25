import { act, screen, within } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { settled } from '../../testing/server'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'
import { filePiece } from '../message-box'
import { current } from '../open'

const window = withWindow()
let talk: Talk
beforeEach(() => {
  talk = new Talk(window.server)
  window.server.on('POST /runs/{run_id}/stop', null).on('DELETE /files/{file_id}', null)
  vi.stubGlobal('requestAnimationFrame', (next: () => void) => setTimeout(next, 0))
})

const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
const waiting = () => screen.queryAllByRole('listitem').filter(item => item.closest('[aria-label="Messages that wait"]'))
const lines = () => waiting().map(item => item.textContent)
const inLine = (at: number, name: string) => within(waiting()[at]!).getByRole('button', { name })
const questions = () => window.server.to('POST /runs').map(({ body }) => body.message.parts.map((part: { text?: string }) => part.text).join())

/** A reply that is being written, and messages that were sent meanwhile. */
async function whileReplying(...texts: string[]) {
  const user = await window.visit('/')
  await user.type(box(), 'One{Enter}')
  await talk.says(words('A long'))
  for (const text of texts) await user.type(box(), `${text}{Enter}`)
  return user
}

test('messages wait in the order they were sent, and only the first can go now', async () => {
  await whileReplying('Two', 'Three')
  expect(lines()).toEqual(['TwoSent nextSend now', 'ThreeSent next'])
})

test('sending one now stops the reply, and the message goes when it has stopped', async () => {
  const user = await whileReplying('Two', 'Three')
  await user.click(inLine(0, 'Send now'))
  expect(window.server.to('POST /runs/{run_id}/stop')).toHaveLength(1)
  expect(questions()).toEqual(['One'])
  await talk.ends([words('A long')], { status: 'stopped' })
  await act(settled)
  expect(questions()).toEqual(['One', 'Two'])
  expect(lines()).toEqual(['ThreeNot sentSend now'])
})

test('what waits is held after a stop, and goes when it is sent by hand', async () => {
  const user = await whileReplying('Two')
  await user.keyboard('{Escape}')
  await talk.ends([words('A long')], { status: 'stopped' })
  expect(lines()).toEqual(['TwoNot sentSend'])
  await user.click(inLine(0, 'Send'))
  await act(settled)
  expect(questions()).toEqual(['One', 'Two'])
  expect(lines()).toEqual([])
})

test('a message that waits goes back into the box to be changed', async () => {
  const user = await whileReplying('Two', 'Three')
  await user.click(inLine(0, 'Edit'))
  expect([box().value, document.activeElement === box()]).toEqual(['Two', true])
  expect(lines()).toEqual(['ThreeSent nextSend now'])
  await user.type(box(), ' or more{Enter}')
  expect(lines()).toEqual(['ThreeSent nextSend now', 'Two or moreSent next'])
})

test('changing a message that waits never replaces what is in the box', async () => {
  const user = await whileReplying('Two')
  await user.type(box(), 'Something else')
  await user.click(inLine(0, 'Edit'))
  expect(box().value).toBe('Something else')
  expect(lines()).toEqual(['TwoSent nextSend now'])
  expect(screen.getByText('Send or clear what is in the message box first.')).toBeTruthy()
})

test('a message that was removed is not sent after the reply', async () => {
  const user = await whileReplying('Two')
  await user.click(inLine(0, 'Remove'))
  expect(lines()).toEqual([])
  await talk.ends([words('Done')])
  await act(settled)
  expect(questions()).toEqual(['One'])
  expect(window.server.to('DELETE /files/{file_id}')).toEqual([])
})

test('a file without words waits under its name, and is deleted when it is removed', async () => {
  const user = await whileReplying()
  act(() => current.get()!.composer.add(filePiece({ type: 'file', file_id: 'f1', name: 'beans.pdf', mime: 'application/pdf', kind: 'pdf', size: 2000 })))
  await user.type(box(), '{Enter}')
  expect(lines()).toEqual(['beans.pdfSent nextSend now'])
  await user.click(inLine(0, 'Remove'))
  expect(window.server.to('DELETE /files/{file_id}').map(({ path }) => path)).toEqual(['/api/files/f1?unsent=true'])
})
