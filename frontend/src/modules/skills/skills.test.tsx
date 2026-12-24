import { screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Skill } from '../../api/types'
import { chooseFiles } from '../../testing/files'
import { refusal } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const skill = (name: string, more: Partial<Skill> = {}): Skill => ({
  id: name,
  name,
  description: `When it is about ${name}.`,
  enabled: true,
  created_at: '2026-12-24T10:00:00Z',
  updated_at: '2026-12-24T10:00:00Z',
  ...more,
})

test('a skill is switched off at once, and back on when the server does not take it', async () => {
  window.server.on('GET /skills', [skill('tea')]).on('PATCH /skills/{skill_id}', () => refusal(500, 'internal', 'Podium could not save this.'))
  const user = await window.visit('/settings/skills')
  await user.click(await screen.findByRole('switch', { name: 'Use tea' }))
  expect(window.server.to('PATCH /skills/{skill_id}')[0]!.body).toEqual({ enabled: false })
  expect(await screen.findByText('Podium could not save this.')).toBeTruthy()
  expect(screen.getByRole<HTMLInputElement>('switch', { name: 'Use tea' }).getAttribute('aria-checked') ?? String(screen.getByRole<HTMLInputElement>('switch', { name: 'Use tea' }).checked)).toBe('true')
})

test('a file is added, and what the server says about it stays to be read', async () => {
  window.server.on('POST /skills/import', { skills: [skill('tea')], notes: ['It has scripts, which Podium does not run.'] })
  const user = await window.visit('/settings/skills')
  await user.click(await screen.findByRole('button', { name: 'Add from a file' }))
  await chooseFiles(user, new File(['---'], 'SKILL.md'))
  expect(await screen.findByText('It has scripts, which Podium does not run.')).toBeTruthy()
  expect(screen.getByText('1 skill added.')).toBeTruthy()
})

test('the instructions are loaded when a skill is opened', async () => {
  window.server
    .on('GET /skills', [skill('tea')])
    .on('GET /skills/{skill_id}', { ...skill('tea'), body: 'Boil water.', files: { 'kinds.md': 'Green, black' } })
    .on('PATCH /skills/{skill_id}', { ...skill('tea'), body: '', files: {} })
  const user = await window.visit('/settings/skills')
  await user.click(await screen.findByRole('button', { name: 'tea' }))
  const text = await screen.findByLabelText<HTMLTextAreaElement>('Instructions')
  expect(text.value).toBe('Boil water.')
  expect(screen.getByText('Files that come with it: kinds.md')).toBeTruthy()
  await user.type(text, ' Wait.')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(window.server.to('PATCH /skills/{skill_id}')[0]!.body).toEqual({ body: 'Boil water. Wait.' })
})

test('a skill chosen with a slash becomes a piece of the message, and one that is off is not offered', async () => {
  window.server.on('GET /skills', [skill('tea'), skill('team', { enabled: false })])
  const user = await window.visit('/')
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
  await user.type(box, '/te')
  const list = await screen.findByRole('listbox', { name: 'Commands' })
  expect(within(list).getAllByRole('option')).toHaveLength(1)
  await user.keyboard('{Enter}')
  expect(box.value).toBe('')
  expect(screen.getByText('/tea')).toBeTruthy()
})

test('a skill that is written out goes along with the words behind it', async () => {
  window.server.on('GET /skills', [skill('tea')])
  const user = await window.visit('/')
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
  await user.type(box, '/tea for two')
  expect(box.value).toBe('for two')
  expect(screen.getByText('/tea')).toBeTruthy()
})

test('a skill opened again shows what was saved elsewhere in the meantime', async () => {
  const whole = (body: string) => ({ ...skill('tea'), body, files: {} })
  window.server.on('GET /skills', [skill('tea')]).on('GET /skills/{skill_id}', whole('Boil water.'))
  const user = await window.visit('/settings/skills')
  await user.click(await screen.findByRole('button', { name: 'tea' }))
  await screen.findByLabelText('Instructions')
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  window.server.on('GET /skills/{skill_id}', whole('Boil water. Wait.'))
  await user.click(screen.getByRole('button', { name: 'tea' }))
  expect((await screen.findByLabelText<HTMLTextAreaElement>('Instructions')).value).toBe('Boil water. Wait.')
})

test('a skill that cannot be loaded says why, and can be tried again', async () => {
  window.server.on('GET /skills', [skill('tea')]).on('GET /skills/{skill_id}', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/settings/skills')
  await user.click(await screen.findByRole('button', { name: 'tea' }))
  expect(await screen.findByText('The disk is full.')).toBeTruthy()
  window.server.on('GET /skills/{skill_id}', { ...skill('tea'), body: 'Boil water.', files: {} })
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByLabelText('Instructions')).toBeTruthy()
})

test('a skill that is being written is not closed by accident', async () => {
  const user = await window.visit('/settings/skills')
  await user.click(await screen.findByRole('button', { name: 'New skill' }))
  await user.type(screen.getByLabelText('Instructions'), 'Boil water.')
  await user.click(screen.getByRole('button', { name: 'Cancel' }))
  await user.click(within(await screen.findByRole('dialog', { name: 'Close without saving?' })).getByRole('button', { name: 'Cancel' }))
  expect(screen.getByLabelText<HTMLTextAreaElement>('Instructions').value).toBe('Boil water.')
})
