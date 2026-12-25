import { screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { someone } from '../../testing/people'
import { withWindow } from '../../testing/window'

const held = withWindow()

test('a module that is switched off disappears, and comes back', async () => {
  const user = await held.visit('/settings/modules')
  const isThere = () => screen.queryByRole('button', { name: /^Search/ }) !== null
  expect(isThere()).toBe(true)
  await user.click(await screen.findByRole('switch', { name: 'Search' }))
  expect(isThere()).toBe(false)
  expect(held.server.to('PATCH /settings')[0]!.body).toEqual({ ui: { off: ['search'] } })
  await user.click(screen.getByRole('switch', { name: 'Search' }))
  expect(isThere()).toBe(true)
})

test('what Podium cannot do without has no switch', async () => {
  await held.visit('/settings/modules', someone({ ui: { off: ['memory'] } }))
  await screen.findByRole('switch', { name: 'Memory' })
  expect(screen.queryByRole('switch', { name: 'Chats' })).toBeNull()
  expect(screen.queryByRole('link', { name: 'Memory' })).toBeNull()
})
