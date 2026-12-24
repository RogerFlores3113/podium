import { act, fireEvent, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { withWindow } from '../../testing/window'

const held = withWindow()

test('the first page of the settings is about the person, and its texts save themselves', async () => {
  const user = await held.visit('/settings', someone({ about: 'Nurse' }))
  const about = await screen.findByLabelText<HTMLTextAreaElement>('About you')
  expect(about.value).toBe('Nurse')
  await user.type(about, ' in Berlin')
  await user.tab()
  expect(held.server.to('PATCH /settings').map(asked => asked.body)).toEqual([{ about: 'Nurse in Berlin' }])
  expect(await screen.findByText('Saved.')).toBeTruthy()
})

test('a text that could not be saved does not claim to be', async () => {
  held.server.on('PATCH /settings', () => refusal(422, 'invalid', 'This text is too long.'))
  const user = await held.visit('/settings/general')
  await user.type(await screen.findByLabelText('How models should answer'), 'Short')
  await user.tab()
  expect(await screen.findByText('This text is too long.')).toBeTruthy()
  expect(screen.queryByText('Saved.')).toBeNull()
})

test('a text that could not be saved stays in its field, and is saved when it is left again', async () => {
  held.server.on('PATCH /settings', () => refusal(500, 'broken', 'Podium could not save that.'))
  const user = await held.visit('/settings/general', someone({ about: 'Nurse' }))
  const about = await screen.findByLabelText<HTMLTextAreaElement>('About you')
  await user.type(about, ' in Berlin')
  await user.tab()
  await screen.findByText('Podium could not save that.')
  expect(about.value).toBe('Nurse in Berlin')
  held.server.on('PATCH /settings', ({ body }) => ({ ...someone().settings, ...body }))
  await user.click(about)
  await user.tab()
  expect(await screen.findByText('Saved.')).toBeTruthy()
  expect(about.value).toBe('Nurse in Berlin')
})

test('what was typed right before the window closes is saved', async () => {
  const user = await held.visit('/settings/general', someone({ about: 'Nurse' }))
  await user.type(await screen.findByLabelText('About you'), ' in Berlin')
  fireEvent(window, new Event('pagehide'))
  await act(settled)
  fireEvent(window, new Event('pageshow')) // the next test has an open window again
  expect(held.server.to('PATCH /settings').map(({ body }) => body)).toEqual([{ about: 'Nurse in Berlin' }])
})

test('the note about Enter follows the switch', async () => {
  const user = await held.visit('/settings/general')
  expect(await screen.findByText('Shift and Enter start a new line.')).toBeTruthy()
  await user.click(screen.getByRole('switch', { name: 'Enter sends the message' }))
  expect(screen.getByText(/Enter starts a new line, Ctrl\+Enter sends/)).toBeTruthy()
})
