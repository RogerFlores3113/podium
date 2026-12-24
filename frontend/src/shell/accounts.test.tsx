import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { authorization } from '../api/client'
import { me } from '../core/me'
import { begin, session, signOut } from '../core/session'
import { someone } from '../testing/people'
import { refusal, settled, withServer } from '../testing/server'
import { App } from './app'

const held = withServer()

/** Stands for Clerk, which cannot be reached from a test. */
const clerk = vi.hoisted(() => ({ isSignedIn: false, hasFailed: false, session: null as null | { getToken(): Promise<string | null> }, signOut: () => Promise.resolve(), key: '' }))
vi.mock('@clerk/react', () => ({
  ClerkProvider({ publishableKey, children }: { publishableKey: string; children: ReactNode }) {
    clerk.key = publishableKey
    return children
  },
  ClerkLoading: () => null,
  ClerkFailed: ({ children }: { children: ReactNode }) => (clerk.hasFailed ? children : null),
  SignIn: () => <p>The form of Clerk</p>,
  useAuth: () => ({ isSignedIn: clerk.isSignedIn }),
  useClerk: () => clerk,
}))

const welcome = (more: object = {}) => ({ mode: 'hosted', version: '1', takes_password: false, clerk_key: 'pk_test_x', takes_guests: true, ...more })

beforeEach(() => {
  Object.assign(clerk, { isSignedIn: false, hasFailed: false, session: null, signOut: vi.fn(() => Promise.resolve()) })
  held.server.on('GET /me', someone())
  session.set({ phase: 'starting' })
})
afterEach(() => {
  clerk.isSignedIn = false // or the door would let them in again at once
  act(() => void signOut())
  me.set(null)
})

async function arrive(more: object = {}): Promise<void> {
  held.server.on('GET /welcome', welcome(more))
  render(<App />)
  await act(begin)
  await act(settled)
}

test('hosted Podium offers its accounts, and a visit without one', async () => {
  await arrive()
  expect(await screen.findByText('The form of Clerk')).toBeTruthy()
  expect(clerk.key).toBe('pk_test_x')
  expect(screen.getByRole('button', { name: 'Try it as a guest' })).toBeTruthy()
})

test('only what works is offered', async () => {
  await arrive({ takes_guests: false, clerk_key: '' })
  expect(screen.queryByRole('button', { name: 'Try it as a guest' })).toBeNull()
  expect(screen.getByText('Nobody can sign in to this Podium yet.')).toBeTruthy()
})

test('someone Clerk knows goes in at once, with a fresh proof for every request', async () => {
  let count = 0
  Object.assign(clerk, { isSignedIn: true, session: { getToken: () => Promise.resolve(`token${++count}`) } })
  await arrive()
  await vi.waitFor(() => expect(session.get().phase).toBe('in'))
  const [first, second] = [await authorization(), await authorization()]
  expect([first.Authorization, second.Authorization]).toEqual(['Bearer token2', 'Bearer token3'])
  expect(localStorage.getItem('podium.session')).toBeNull()
})

test('a person Podium refuses learns why, and can take another account', async () => {
  Object.assign(clerk, { isSignedIn: true, session: { getToken: () => Promise.resolve('odd') } })
  held.server.on('GET /me', () => refusal(401, 'signed_out', 'Sign in again.'))
  await arrive()
  expect(await screen.findByText('Sign in again.')).toBeTruthy()
  expect(held.server.to('GET /me')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: 'Use another account' }))
  expect(clerk.signOut).toHaveBeenCalledOnce()
})

test('without a line to Clerk nothing counts as signed out', async () => {
  Object.assign(clerk, { isSignedIn: true, session: { getToken: () => Promise.reject(new Error('offline')) } })
  await arrive()
  expect(await screen.findByText(/^Podium does not answer/)).toBeTruthy()
})

test('when what Clerk needs does not load, it says so', async () => {
  clerk.hasFailed = true
  await arrive()
  expect(await screen.findByText(/^The sign-in did not load/)).toBeTruthy()
})
