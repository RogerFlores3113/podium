import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, expect, test } from 'vitest'
import { me } from '../core/me'
import { begin, session, signOut } from '../core/session'
import { someone } from '../testing/people'
import { refusal, settled, withServer } from '../testing/server'
import { App } from './app'

const held = withServer()
const welcome = (more: object = {}) => ({ mode: 'local', version: '1', takes_password: true, clerk_key: '', takes_guests: false, ...more })
const away = () => {
  throw new TypeError('Failed to fetch')
}

beforeEach(() => {
  held.server.on('GET /me', someone())
  session.set({ phase: 'starting' })
})
afterEach(() => {
  act(() => signOut())
  me.set(null)
})

async function arrive(): Promise<void> {
  render(<App />)
  await act(begin)
  await act(settled)
}
const field = () => screen.getByLabelText<HTMLInputElement>('Password')
const enter = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Sign in' })

test('the right password opens Podium, and the next visit does not ask for it', async () => {
  held.server.on('GET /welcome', welcome()).on('POST /session', { token: 'fresh' })
  await arrive()
  expect([field().type, document.activeElement === field(), enter().disabled]).toEqual(['password', true, true])
  await userEvent.type(field(), 'open sesame{Enter}')
  await act(settled)
  expect(held.server.to('POST /session').map(({ body }) => body)).toEqual([{ password: 'open sesame' }])
  expect(session.get().phase).toBe('in')
  expect(screen.queryByLabelText('Password')).toBeNull()
  expect(localStorage.getItem('podium.session')).toBe('"fresh"')
})

test('a wrong password says so at the field, and can be typed again', async () => {
  held.server
    .on('GET /welcome', welcome())
    .on('POST /session', ({ body }) => (body.password === 'right' ? { token: 'fresh' } : refusal(401, 'signed_out', 'This password is not right.')))
  await arrive()
  await userEvent.type(field(), 'wrong{Enter}')
  await act(settled)
  const note = screen.getByText('This password is not right.')
  expect(field().getAttribute('aria-describedby')?.split(' ')).toContain(note.id)
  expect([field().value, enter().disabled]).toEqual(['wrong', false])
  await userEvent.clear(field())
  await userEvent.type(field(), 'right{Enter}')
  await act(settled)
  expect(session.get().phase).toBe('in')
})

test('a password is sent only once while Podium looks at it', async () => {
  held.server.on('GET /welcome', welcome()).on('POST /session', () => new Promise(() => {}))
  await arrive()
  await userEvent.type(field(), 'open sesame')
  await userEvent.dblClick(enter())
  expect(enter().disabled).toBe(true)
  expect(held.server.to('POST /session')).toHaveLength(1)
})

test('without a password, it says how to get in from this computer', async () => {
  held.server.on('GET /welcome', welcome({ takes_password: false }))
  await arrive()
  expect(screen.getByText(/in a terminal on this computer/).textContent).toBe('Run podium in a terminal on this computer. It opens this page and signs you in.')
  expect(screen.queryByLabelText('Password')).toBeNull()
})

test('when Podium is away it says so, and trying again shows the way in once it is back', async () => {
  held.server.on('GET /welcome', away)
  await arrive()
  expect(screen.getByRole('alert').textContent).toMatch(/^Podium does not answer/)
  expect(screen.queryByLabelText('Password')).toBeNull()
  held.server.on('GET /welcome', welcome())
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
  await act(settled)
  expect(screen.queryByRole('alert')).toBeNull()
  expect(field()).toBeTruthy()
})

test('a guest goes in without an account', async () => {
  held.server.on('GET /welcome', welcome({ mode: 'hosted', takes_password: false, takes_guests: true })).on('POST /guest/session', { token: 'guest' })
  await arrive()
  await userEvent.click(screen.getByRole('button', { name: 'Try it as a guest' }))
  await act(settled)
  expect(session.get().phase).toBe('in')
})

test('a guest who cannot come in learns why', async () => {
  held.server
    .on('GET /welcome', welcome({ mode: 'hosted', takes_password: false, takes_guests: true }))
    .on('POST /guest/session', () => refusal(429, 'rate_limited', 'Too many guests came from here today.'))
  await arrive()
  await userEvent.click(screen.getByRole('button', { name: 'Try it as a guest' }))
  await act(settled)
  expect(screen.getByRole('alert').textContent).toBe('Too many guests came from here today.')
  expect(session.get().phase).toBe('out')
})
