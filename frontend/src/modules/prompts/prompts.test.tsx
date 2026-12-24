import { act, screen, within } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import type { Prompt } from '../../api/types'
import { command } from '../../core/commands'
import { refusal } from '../../testing/server'
import { withWindow } from '../../testing/window'
import { tidy } from './dialogs'
import { filled, placesIn } from './placeholders'

const window = withWindow()
afterEach(() => void Reflect.deleteProperty(document, 'execCommand'))
const prompt = (name: string, content: string): Prompt => ({ id: name, name, content, created_at: '2026-12-24T10:00:00Z', updated_at: '2026-12-24T10:00:00Z' })
/** Whether a dialog was open each time the browser was asked to type something for the person. */
function whenWritten(): boolean[] {
  const isOpen: boolean[] = []
  document.execCommand = () => {
    isOpen.push(document.querySelector('dialog[open]') !== null)
    return false
  }
  return isOpen
}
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
  const offered = screen.getByRole('option', { name: /letter/ })
  expect([box().getAttribute('aria-controls'), box().getAttribute('aria-activedescendant')]).toEqual([screen.getByRole('listbox', { name: 'Commands' }).id, offered.id])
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
  expect(window.server.to('PATCH /prompts/{prompt_id}')[0]!.body).toEqual({ content: 'Explain that.' })
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a new prompt can be written from anywhere', async () => {
  await window.visit('/')
  act(() => command('newPrompt')!.run())
  expect(screen.getByRole('dialog', { name: 'New prompt' })).toBeTruthy()
})

test('a name of 64 characters never ends with the hyphen it was cut at', () => {
  expect(tidy(`${'a'.repeat(63)} and more`)).toBe('a'.repeat(63))
})

test('a name that no slash can bring up says what it needs', async () => {
  const user = await window.visit('/settings/prompts')
  await user.click(await screen.findByRole('button', { name: 'New prompt' }))
  await user.type(screen.getByLabelText('Name'), '要約')
  expect(screen.getByText('It is typed after a slash, so it needs letters from a to z or digits.')).toBeTruthy()
})

test('only what was changed is saved, so another window keeps what it saved', async () => {
  window.server.on('GET /prompts', [prompt('explain', 'Explain this.')]).on('PATCH /prompts/{prompt_id}', prompt('explain', 'Explain that.'))
  const user = await window.visit('/settings/prompts')
  await user.click(await screen.findByRole('button', { name: '/explain' }))
  await user.type(screen.getByLabelText('Prompt'), ' Slowly.')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(window.server.to('PATCH /prompts/{prompt_id}')[0]!.body).toEqual({ content: 'Explain this. Slowly.' })
})

test('a prompt with text in it is not closed by accident', async () => {
  const user = await window.visit('/settings/prompts')
  await user.click(await screen.findByRole('button', { name: 'New prompt' }))
  const dialog = () => screen.queryByRole('dialog', { name: 'New prompt' })
  await user.type(screen.getByLabelText('Prompt'), 'A long text')
  await user.keyboard('{Escape}')
  await user.click(within(await screen.findByRole('dialog', { name: 'Close without saving?' })).getByRole('button', { name: 'Cancel' }))
  expect(screen.getByLabelText<HTMLTextAreaElement>('Prompt').value).toBe('A long text')
  await user.click(within(dialog()!).getByRole('button', { name: 'Cancel' }))
  await user.click(await screen.findByRole('button', { name: 'Close without saving' }))
  expect(dialog()).toBeNull()
})

test('a prompt nobody has written in closes at once', async () => {
  const user = await window.visit('/settings/prompts')
  await user.click(await screen.findByRole('button', { name: 'New prompt' }))
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('a text that is put into a place keeps its lines, and any word can name a place', async () => {
  window.server.on('GET /prompts', [prompt('sum', 'Sum up {{constructor}}')])
  const user = await window.visit('/')
  await user.type(box(), '/sum{Enter}')
  const field = await screen.findByLabelText<HTMLTextAreaElement>('constructor')
  expect(field.value).toBe('')
  await user.click(field)
  await user.paste('One\nTwo')
  await user.keyboard('{Shift>}{Enter}{/Shift}Three{Enter}')
  expect(box().value).toBe('Sum up One\nTwo\nThree')
})

test('the prompt whose name begins with what was typed comes first, also in capitals', async () => {
  window.server.on('GET /prompts', [prompt('a-letter', 'One'), prompt('letter', 'Two')])
  const user = await window.visit('/')
  await user.type(box(), '/LET{Enter}')
  expect(box().value).toBe('Two')
})

test('a prompt goes into the message only when its dialog is gone, which would get the text otherwise', async () => {
  window.server.on('GET /prompts', [prompt('letter', 'Write to {{name}}.')])
  const user = await window.visit('/')
  await user.type(box(), '/le{Enter}')
  await user.type(await screen.findByLabelText('name'), 'Ada')
  const isOpen = whenWritten()
  await user.keyboard('{Enter}')
  expect(box().value).toBe('Write to Ada.')
  expect(isOpen).toEqual([false])
})
