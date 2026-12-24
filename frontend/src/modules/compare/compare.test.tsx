import { screen, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { expect, test } from 'vitest'
import type { NewReply } from '../../api/schema'
import { someone } from '../../testing/people'
import { Talk, words } from '../../testing/talk'
import { connection, model, withWindow } from '../../testing/window'

const window = withWindow()
const box = () => screen.getByRole('textbox', { name: 'Message' })
const column = (name: string) => within(screen.getByRole('region', { name }))

async function askTwo(): Promise<{ talk: Talk; user: UserEvent }> {
  window.server.on('GET /connections', [connection({ models: [model('fast-1', { name: 'Fast 1' }), model('slow-1')] })]).on('PATCH /chats/{chat_id}', ({ body }) => body)
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: /^Model:/ }))
  await user.click(screen.getByRole('switch', { name: 'Ask several models at once' }))
  await user.click(screen.getByRole('option', { name: /slow-1/ }))
  await user.keyboard('{Escape}')
  await user.type(box(), 'Which beans?{Enter}')
  return { talk, user }
}

test('replies to the same question are written side by side, and the chat goes on with the chosen one', async () => {
  const { talk, user } = await askTwo()
  await talk.says(words('Runner beans'))
  expect(column('Fast 1').getByText('Runner beans')).toBeTruthy()
  expect(column('slow-1').getByText('Runner beans')).toBeTruthy()
  await talk.ends([words('Runner beans.')])
  expect(screen.getByRole('region', { current: true })).toBe(screen.getByRole('region', { name: 'Fast 1' }))

  await user.click(screen.getByRole('button', { name: 'Go on with slow-1' }))
  expect(column('slow-1').getByText('The chat goes on from here')).toBeTruthy()
  expect(window.server.to('PATCH /chats/{chat_id}').at(-1)!.body).toEqual({ leaf_id: talk.asked.replies[1].id })
  await user.type(box(), 'Why?{Enter}')
  expect(talk.asked.parent_id).toBe(window.server.to('POST /runs')[0]!.body.replies[1].id)
  expect(talk.asked.replies.map((reply: NewReply) => reply.model.model_id)).toEqual(['slow-1'])
  expect(screen.queryAllByRole('region', { name: /1$/ })).toEqual([])
  expect(screen.getByText('Runner beans.')).toBeTruthy()
})

test('going on without choosing asks all of them again, below the first reply', async () => {
  const { talk, user } = await askTwo()
  await talk.ends([words('Runner beans.')])
  await user.type(box(), 'Why?{Enter}')
  expect(talk.asked.parent_id).toBe(window.server.to('POST /runs')[0]!.body.replies[0].id)
  expect(talk.asked.replies).toHaveLength(2)
})

test('a reply that was cut off goes on alone, with the model that wrote it', async () => {
  const { talk, user } = await askTwo()
  await talk.ends([words('Runner')], { status: 'stopped' })
  await user.click(column('Fast 1').getByRole('button', { name: 'Continue' }))
  expect(talk.asked).toMatchObject({ parent_id: window.server.to('POST /runs')[0]!.body.replies[0].id, message: { parts: [{ text: 'Continue where you stopped.' }] } })
  expect(talk.asked.replies.map((reply: NewReply) => reply.model.model_id)).toEqual(['fast-1'])
})

test('a choice made while they are still being written is kept too', async () => {
  const { talk, user } = await askTwo()
  await talk.says(words('Runner'))
  await user.click(screen.getByRole('button', { name: 'Go on with slow-1' }))
  expect(window.server.to('PATCH /chats/{chat_id}').at(-1)!.body).toEqual({ leaf_id: talk.asked.replies[1].id })
})

test('one reply stays in the column of the chat', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(box(), 'Which beans?{Enter}')
  await talk.ends([words('Runner beans.')])
  expect(screen.queryByRole('region', { name: 'Fast 1' })).toBeNull()
})

test('without comparing there is no way to ask several', async () => {
  const user = await window.visit('/', someone({ ui: { off: ['compare'] } }))
  await user.click(screen.getByRole('button', { name: /^Model:/ }))
  expect(screen.queryByRole('switch', { name: 'Ask several models at once' })).toBeNull()
})
