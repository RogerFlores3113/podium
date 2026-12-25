import { screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { session } from '../../core/session'
import { someone } from '../../testing/people'
import { withWindow } from '../../testing/window'

const window = withWindow()
const hosted = { connections: true, mcp_programs: false, modules: false }

test('signing out forgets what this browser knew and leads to the door', async () => {
  localStorage.setItem('podium.draft.new', '{"text":"private"}')
  const user = await window.visit('/settings/general')
  expect(screen.getByText(/run podium open in a terminal/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Sign out' }))
  expect(session.get().phase).toBe('out')
  expect(localStorage.getItem('podium.draft.new')).toBeNull()
})

test('guests see that it ends, and the way to an account', async () => {
  const user = await window.visit('/', someone({}, { guest: true, abilities: { ...hosted, connections: false } }))
  expect(screen.getByText(/^You are a guest/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Sign in' }))
  expect(session.get().phase).toBe('out')
})

test('nobody else hears of guests', async () => {
  await window.visit('/', someone({}, { abilities: hosted }))
  expect(screen.queryByText(/guest/)).toBeNull()
})
