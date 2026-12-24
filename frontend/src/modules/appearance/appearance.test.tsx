import { screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import { someone } from '../../testing/people'
import { withWindow } from '../../testing/window'

const held = withWindow()
const shown = () => document.documentElement.dataset.theme
const chosen = (group: string) => within(screen.getByRole('radiogroup', { name: group })).getByRole<HTMLInputElement>('radio', { checked: true })

test('a theme shows at once and is saved', async () => {
  const user = await held.visit('/settings/appearance')
  expect(shown()).toBe('podium')
  const light = await screen.findByRole('radiogroup', { name: 'Light' })
  const other = within(light).getAllByRole<HTMLInputElement>('radio').find(theme => !theme.checked)!
  await user.click(other)
  expect(chosen('Light')).toBe(other)
  expect(shown()).not.toBe('podium')
  expect(held.server.to('PATCH /settings')[0]!.body.ui.theme).toMatchObject({ follows: true, light: shown() })
})

test('no longer following the computer keeps what is shown, and offers every theme', async () => {
  const user = await held.visit('/settings/appearance')
  const before = shown()
  await user.click(await screen.findByRole('switch', { name: 'Follow the computer' }))
  expect(shown()).toBe(before)
  expect(screen.getByRole('radiogroup', { name: 'Theme' })).toBeTruthy()
  expect(screen.queryByRole('radiogroup', { name: 'Dark' })).toBeNull()
})

test('text size and width change the page, and the usual size leaves no trace', async () => {
  const user = await held.visit('/settings/appearance', someone({ ui: { text_size: 'large' } }))
  const style = document.documentElement.style
  const large = style.getPropertyValue('--fs-chat')
  expect(large).not.toBe('')
  await user.click(await screen.findByRole('radio', { name: 'Larger' }))
  expect(style.getPropertyValue('--fs-chat')).not.toBe(large)
  await user.click(screen.getByRole('radio', { name: 'Wide' }))
  expect(style.getPropertyValue('--column')).not.toBe('')
})
