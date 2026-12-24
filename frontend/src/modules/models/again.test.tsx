import { screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { Talk, words } from '../../testing/talk'
import { connection, model, withWindow } from '../../testing/window'

const window = withWindow()

test('another model can answer the same message', async () => {
  window.server.on('GET /connections', [connection({ models: [model('fast-1', { name: 'Fast 1' }), model('slow-1')] })])
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Which beans?{Enter}')
  await talk.ends([words('Runner beans.')])
  const question = talk.asked.message!.id
  await user.click(screen.getAllByRole('button', { name: 'More' }).at(-1)!)
  await user.click(screen.getByRole('menuitem', { name: 'Try again with another model' }))
  expect(screen.getByRole('option', { name: /Fast 1/ }).getAttribute('aria-selected')).toBe('true')
  await user.click(screen.getByRole('option', { name: /slow-1/ }))
  expect(talk.asked).toMatchObject({ parent_id: question, replies: [{ model: { connection_id: 'conn', model_id: 'slow-1' } }] })
  expect(talk.asked.message).toBeNull()
  expect(screen.queryByRole('dialog', { name: 'Try again with' })).toBeNull()
})

test('with a single model there is no other to try', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Which beans?{Enter}')
  await talk.ends([words('Runner beans.')])
  for (const more of screen.queryAllByRole('button', { name: 'More' })) await user.click(more)
  expect(screen.queryByRole('menuitem', { name: 'Try again with another model' })).toBeNull()
})
