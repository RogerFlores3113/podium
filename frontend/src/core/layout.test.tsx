import { act, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { signInAs } from '../testing/people'
import { closePanel, drawer, makeRoom, openPanel, panel, sidebar, toggleSidebar, useNarrow } from './layout'
import { me } from './me'
import { navigate } from './router'

const width = Object.assign(new EventTarget(), { matches: false })
const become = (isNarrow: boolean) => {
  width.matches = isNarrow
  width.dispatchEvent(new Event('change'))
}
beforeEach(() => {
  width.matches = false
  vi.stubGlobal('matchMedia', () => width)
  signInAs()
})
afterEach(() => {
  me.set(null)
  vi.unstubAllGlobals()
})

test('the button of the sidebar moves the one that belongs to the width of the window', () => {
  toggleSidebar()
  expect([sidebar.get(), drawer.get()]).toEqual([false, false])
  become(true)
  toggleSidebar()
  expect([sidebar.get(), drawer.get()]).toEqual([false, true])
})

test('in a narrow window the sidebar goes away when another page opens', () => {
  become(true)
  toggleSidebar()
  navigate('/files')
  expect(drawer.get()).toBe(false)
})

test('a view hears when the window gets narrow while it is open', () => {
  const Width = () => <p>{useNarrow() ? 'narrow' : 'wide'}</p>
  const { unmount } = render(<Width />)
  expect(screen.getByText('wide')).toBeTruthy()
  act(() => become(true))
  expect(screen.getByText('narrow')).toBeTruthy()
  unmount()
})

test('there is one panel, and it is empty for the next person', () => {
  openPanel('file', 'a')
  openPanel('page', 'b')
  expect(panel.get()).toEqual({ id: 'page', value: 'b' })
  closePanel()
  expect(panel.get()).toBeNull()
  openPanel('file', 'secret')
  me.set(null)
  signInAs()
  expect(panel.get()).toBeNull()
})

test('the panel makes room for the message box only where it covers it', () => {
  openPanel('file', 'a')
  makeRoom()
  expect(panel.get()).toEqual({ id: 'file', value: 'a' })
  become(true)
  makeRoom()
  expect(panel.get()).toBeNull()
})
