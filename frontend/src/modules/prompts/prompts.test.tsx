import { act, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Prompt } from '../../api/types'
import { command } from '../../core/commands'
import { refusal } from '../../testing/server'
import { withWindow } from '../../testing/window'
import { tidy } from './dialogs'
import { filled, placesIn } from './placeholders'

const window = withWindow()
const prompt = (name: string, content: string): Prompt => ({ id: name, name, content, created_at: '2026-12-24T10:00:00Z', updated_at: '2026-12-24T10:00:00Z' })
const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })

test('places between braces are found once each and filled in, and those without a value stay', () => {
  const text = 'About {{ topic }} for {{reader}}: {{topic}}, not {this} or {{}}'
  expect(placesIn(text)).toEqual(['topic', 'reader'])
  expect(filled(text, { topic: 'tea' })).toBe('About tea for {{reader}}: tea, not {this} or {{}}')
  expect(filled('{{a}}', { a: '$& {{b}}' })).toBe('$& {{b}}')
})

test('a name is made fit for typing it after a slash', () => {
  expect(tidy('  Résumé für Kurz & Gut! ')).toBe('resume-fur-kurz-gut')
  expect(tidy('***')).toBe('')
})

test('a prompt typed with a slash replaces the text, and asks for what changes', async () => {
  window.server.on('GET /prompts', [prompt('explain', 'Explain this.'), prompt('letter', 'Write to {{name}} about {{topic}}.')])
  const user = await window.visit('/')
  await user.type(box(), '/le')
  await user.keyboard('{Enter}')
  const dialog = await screen.findByRole('dialog', { name: 'letter' })
  await user.type(within(dialog).getByLabelText('name'), 'Ada')
  await user.type(within(dialog).getByLabelText('topic'), 'tea{Enter}')
  expect(box().value).toBe('Write to Ada about tea.')
  await user.clear(box())
  await user.type(box(), '/exp{Enter}')
  expect(box().value).toBe('Explain this.')
})

test('a prompt that cannot be saved keeps what was written and says why', async () => {
  window.server.on('POST /prompts', () => refusal(409, 'name_taken', 'There is a prompt with this name.'))
  const user = await window.visit('/settings/prompts')
  await user.click(await screen.findByRole('button', { name: 'New prompt' }))
  await user.type(screen.getByLabelText('Name'), 'My Prompt')
  expect(screen.getByText('You get it with /my-prompt')).toBeTruthy()
  await user.type(screen.getByLabelText('Prompt'), 'Text')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('There is a prompt with this name.')).toBeTruthy()
  expect(window.server.to('POST /prompts')[0]!.body).toEqual({ name: 'my-prompt', content: 'Text' })
})

test('a prompt is opened from the list and changed', async () => {
  window.server.on('GET /prompts', [prompt('explain', 'Explain this.')]).on('PATCH /prompts/{prompt_id}', prompt('explain', 'Explain that.'))
  const user = await window.visit('/settings/prompts')
  await user.click(await screen.findByRole('button', { name: '/explain' }))
  await user.clear(screen.getByLabelText('Prompt'))
  await user.type(screen.getByLabelText('Prompt'), 'Explain that.')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(window.server.to('PATCH /prompts/{prompt_id}')[0]!.body).toEqual({ name: 'explain', content: 'Explain that.' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a new prompt can be written from anywhere', async () => {
  await window.visit('/')
  act(() => command('newPrompt')!.run())
  expect(screen.getByRole('dialog', { name: 'New prompt' })).toBeTruthy()
})
