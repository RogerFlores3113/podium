import { act, screen, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { expect, test } from 'vitest'
import type { Prompt } from '../../api/types'
import { refusal, settled } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const prompt = (name: string, content: string): Prompt => ({ id: name, name, content, created_at: '2026-12-24T10:00:00Z', updated_at: '2026-12-24T10:00:00Z' })
const names = () => within(screen.getByRole('list', { name: 'Prompts' })).getAllByRole('listitem').map(row => row.textContent)

async function choose(user: UserEvent, name: string, entry: string): Promise<void> {
  await user.click(await screen.findByRole('button', { name: `Menu of ${name}` }))
  await user.click(screen.getByRole('menuitem', { name: entry }))
}

test('prompts are listed with their first line', async () => {
  window.server.on('GET /prompts', [prompt('letter', 'Dear {{name}},\nthank you.'), prompt('sum', 'Sum it up.')])
  await window.visit('/settings/prompts')
  await screen.findByRole('list', { name: 'Prompts' })
  expect(names()).toEqual(['/letterDear {{name}},', '/sumSum it up.'])
})

test('without any prompt it says how they are used', async () => {
  await window.visit('/settings/prompts')
  expect(await screen.findByText('Text you use again and again. Type / in an empty message to get it.')).toBeTruthy()
  expect(screen.queryByRole('list', { name: 'Prompts' })).toBeNull()
})

test('prompts that cannot be loaded say why, and are there after another try', async () => {
  window.server.on('GET /prompts', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/settings/prompts')
  expect((await screen.findByRole('alert')).textContent).toContain('The disk is full.')
  window.server.on('GET /prompts', [prompt('sum', 'Sum it up.')])
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  await act(settled)
  expect(names()).toEqual(['/sumSum it up.'])
})

test('a copy of a prompt is a new one with a name of its own', async () => {
  window.server.on('GET /prompts', [prompt('sum', 'Sum it up.')]).on('POST /prompts', prompt('sum-2', 'Sum it up.'))
  const user = await window.visit('/settings/prompts')
  await choose(user, 'sum', 'Make a copy')
  expect(screen.getByLabelText<HTMLInputElement>('Name').value).toBe('sum-2')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  await act(settled)
  expect(window.server.to('POST /prompts').map(({ body }) => body)).toEqual([{ name: 'sum-2', content: 'Sum it up.' }])
})

test('a deleted prompt can be brought back, and is deleted on the server only when nobody does', async () => {
  let all = [prompt('letter', 'Dear you,'), prompt('sum', 'Sum it up.')]
  window.server.on('GET /prompts', () => all).on('DELETE /prompts/{prompt_id}', () => ((all = [all[0]!]), null))
  const user = await window.visit('/settings/prompts')
  await choose(user, 'sum', 'Delete')
  expect(names()).toEqual(['/letterDear you,'])
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  expect(names()).toHaveLength(2)
  expect(window.server.to('DELETE /prompts/{prompt_id}')).toEqual([])
  await choose(user, 'sum', 'Delete')
  await user.click(screen.getByRole('button', { name: 'Close' }))
  await act(settled)
  expect(window.server.to('DELETE /prompts/{prompt_id}').map(({ path }) => path)).toEqual(['/api/prompts/sum'])
  expect(names()).toEqual(['/letterDear you,'])
})
