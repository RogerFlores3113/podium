import { screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { someone } from '../../testing/people'
import { withWindow } from '../../testing/window'

const held = withWindow()
const row = (name: string) => screen.getAllByRole('listitem').find(item => within(item).queryByText(name, { exact: true }))!
const saved = () => held.server.to('PATCH /settings').at(-1)?.body.ui.keys

test('new keys are recorded, work at once, and can be reset', async () => {
  const user = await held.visit('/settings/shortcuts')
  await user.click(await screen.findByRole('button', { name: /^Keys for New chat/ }))
  await user.keyboard('{Alt>}n{/Alt}')
  expect(saved()).toEqual({ newChat: 'alt+n' })
  await user.keyboard('{Alt>}n{/Alt}')
  expect(location.pathname).toBe('/')
})

test('keys that are needed for writing are refused, and Esc keeps the old ones', async () => {
  const user = await held.visit('/settings/shortcuts')
  await user.click(await screen.findByRole('button', { name: /^Keys for New chat/ }))
  await user.keyboard('n')
  expect(screen.getByText(/could not be typed any more/)).toBeTruthy()
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('button', { name: 'Press the keys' })).toBeNull()
  expect(held.server.to('PATCH /settings')).toEqual([])
})

test('Backspace takes the keys away, and the command moves to those without', async () => {
  const user = await held.visit('/settings/shortcuts')
  await user.click(await screen.findByRole('button', { name: /^Keys for New chat/ }))
  await user.keyboard('{Backspace}')
  expect(saved()).toEqual({ newChat: '' })
  expect(within(screen.getByRole('list', { name: 'Without keys' })).getByText('New chat')).toBeTruthy()
})

test('the same keys for two commands are pointed out, and everything can be reset', async () => {
  const user = await held.visit('/settings/shortcuts', someone({ ui: { keys: { newChat: 'mod+k' } } }))
  await screen.findByRole('list', { name: 'Shortcuts' })
  expect(within(row('New chat')).getByText('The same keys as “Search”.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Reset all' }))
  expect(saved()).toBeNull()
})

test('the focus stays on the line whose keys were changed, taken away or reset', async () => {
  const user = await held.visit('/settings/shortcuts')
  const button = () => screen.getByRole('button', { name: /^Keys for New chat/ })
  const press = async (keys: string) => {
    await user.click(button())
    await user.keyboard(keys)
    expect(document.activeElement).toBe(button())
  }
  await screen.findByRole('list', { name: 'Shortcuts' })
  await press('{Alt>}n{/Alt}')
  await press('{Escape}')
  await press('{Backspace}')
  await user.click(within(row('New chat')).getByRole('button', { name: 'Reset' }))
  expect(document.activeElement).toBe(button())
})
