import { act, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { drawer, NARROW, openPanel } from '../core/layout'
import type { Module } from '../core/module'
import { modules, register } from '../core/registry'
import { navigate } from '../core/router'
import { settled } from '../testing/server'
import { withWindow } from '../testing/window'
import { PanelHead } from './panel'

const held = withWindow()
const width = Object.assign(new EventTarget(), { matches: false })
const escaped = vi.fn()

/** Something that Esc does elsewhere, and a panel to open. */
const beside: Module = {
  id: 'beside',
  name: 'Beside',
  about: '',
  fills: {
    command: [{ id: 'escaped', name: 'Escaped', keys: 'escape', run: escaped }],
    panel: [{ id: 'note', view: ({ value }: { value: unknown }) => <PanelHead title={String(value)} /> }],
  },
}

beforeEach(() => {
  width.matches = false
  vi.stubGlobal('matchMedia', (query: string) => (query === NARROW ? width : new EventTarget()))
})
afterEach(() => {
  vi.unstubAllGlobals()
  escaped.mockReset()
})

const show = () => screen.queryByRole('button', { name: 'Show sidebar' })
const hide = () => screen.queryByRole('button', { name: 'Hide sidebar' })
const main = () => document.querySelector('main')!

test('with the keyboard, the sidebar goes and comes back without losing the focus', async () => {
  const user = await held.visit('/files')
  hide()!.focus()
  await user.keyboard('{Enter}')
  await waitFor(() => expect(document.activeElement).toBe(show()))
  await user.keyboard('{Enter}')
  await waitFor(() => expect(document.activeElement).toBe(hide()))
})

test('hiding the sidebar leaves the focus alone when it is somewhere else', async () => {
  const user = await held.visit('/')
  const box = await screen.findByRole('textbox', { name: 'Message' })
  box.focus()
  await user.keyboard('{Control>}b{/Control}')
  await act(settled)
  expect(hide()).toBeNull()
  expect(document.activeElement).toBe(box)
})

test('in a narrow window the sidebar covers the page, and Esc closes only the sidebar', async () => {
  width.matches = true
  const user = await held.visit('/files')
  register(beside)
  await user.click(show()!)
  expect(document.activeElement).toBe(hide())
  expect(main().hasAttribute('inert')).toBe(true)
  await user.keyboard('{Escape}')
  await waitFor(() => expect(document.activeElement).toBe(show()))
  expect([hide(), main().hasAttribute('inert')]).toEqual([null, false])
  expect(escaped).not.toHaveBeenCalled()
  await user.keyboard('{Escape}')
  expect(escaped).toHaveBeenCalledOnce()
})

test('a click beside the sidebar of a narrow window closes it', async () => {
  width.matches = true
  const user = await held.visit('/files')
  await user.click(show()!)
  await user.click(screen.getByRole('button', { name: 'Close the sidebar' }))
  await waitFor(() => expect(document.activeElement).toBe(show()))
  expect(drawer.get()).toBe(false)
})

test('a page that wants the focus itself gets it when the sidebar led there', async () => {
  width.matches = true
  const user = await held.visit('/files')
  await user.click(show()!)
  act(() => navigate('/'))
  await act(settled)
  expect(document.activeElement).toBe(await screen.findByRole('textbox', { name: 'Message' }))
})

test('closing a panel leads back to what opened it', async () => {
  const user = await held.visit('/files')
  register(beside)
  hide()!.focus()
  act(() => openPanel('note', 'Beans'))
  const panel = screen.getByRole('complementary', { name: 'Beans' })
  expect(document.activeElement).toBe(hide()) // it is only beside the page
  within(panel).getByRole('button', { name: 'Close' }).focus()
  await user.keyboard('{Enter}')
  await waitFor(() => expect(document.activeElement).toBe(hide()))
})

test('in a narrow window a panel covers the page and takes the focus', async () => {
  width.matches = true
  const user = await held.visit('/files')
  register(beside)
  show()!.focus()
  act(() => openPanel('note', 'Beans'))
  const panel = screen.getByRole('complementary', { name: 'Beans' })
  expect(document.activeElement).toBe(panel)
  expect(main().hasAttribute('inert')).toBe(true)
  await user.click(within(panel).getByRole('button', { name: 'Close' }))
  await waitFor(() => expect(document.activeElement).toBe(show()))
  expect(main().hasAttribute('inert')).toBe(false)
})

test('Esc in a panel closes only the panel, and beside it the key is for the page', async () => {
  const user = await held.visit('/files')
  act(() => modules.set(now => [beside, ...now])) // its Esc is asked before the one of the panel, like the one that stops a reply
  hide()!.focus()
  act(() => openPanel('note', 'Beans'))
  await user.keyboard('{Escape}')
  expect(escaped).toHaveBeenCalledOnce()
  within(screen.getByRole('complementary', { name: 'Beans' })).getByRole('button', { name: 'Close' }).focus()
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('complementary', { name: 'Beans' })).toBeNull()
  expect(escaped).toHaveBeenCalledOnce()
})

test('a panel nobody can show does not lock the page', async () => {
  width.matches = true
  await held.visit('/files')
  act(() => openPanel('gone', 'x'))
  expect(modules.get().some(({ id }) => id === 'gone')).toBe(false)
  expect(main().hasAttribute('inert')).toBe(false)
})
