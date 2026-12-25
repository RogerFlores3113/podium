import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { MenuButton, type MenuItem } from './menu'

const [rename, archive, remove] = [vi.fn(), vi.fn(), vi.fn()]
const items = (): MenuItem[] => [
  { name: 'Rename', run: rename },
  { name: 'Archive', run: archive, disabled: true },
  'line',
  { title: 'Danger' },
  { name: 'Delete', run: remove, danger: true },
]
const shown = () => render(<><MenuButton label="More" items={items} /><button>Elsewhere</button></>)
const open = () => userEvent.click(screen.getByRole('button', { name: 'More' }))

test('a menu opens with its first entry in focus and runs what is chosen', async () => {
  shown()
  await open()
  expect(screen.getByRole('menu', { name: 'More' })).toBeTruthy()
  expect(document.activeElement?.textContent).toBe('Rename')
  await userEvent.keyboard('{Enter}')
  expect(rename).toHaveBeenCalledOnce()
  expect(screen.queryByRole('menu')).toBeNull()
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'More' }))
})

test('arrows skip what cannot be used and go round at the ends', async () => {
  shown()
  await open()
  await userEvent.keyboard('{ArrowDown}')
  expect(document.activeElement?.textContent).toBe('Delete')
  await userEvent.keyboard('{ArrowDown}')
  expect(document.activeElement?.textContent).toBe('Rename')
  await userEvent.keyboard('{ArrowUp}')
  expect(document.activeElement?.textContent).toBe('Delete')
  await userEvent.keyboard('{Home}')
  expect(document.activeElement?.textContent).toBe('Rename')
})

test('a letter goes to the entry that begins with it', async () => {
  shown()
  await open()
  await userEvent.keyboard('d')
  expect(document.activeElement?.textContent).toBe('Delete')
})

test('Esc, a click elsewhere and a second click on the button all close it', async () => {
  shown()
  await open()
  await userEvent.keyboard('{Escape}')
  expect(screen.queryByRole('menu')).toBeNull()
  await open()
  await userEvent.click(screen.getByText('Elsewhere'))
  expect(screen.queryByRole('menu')).toBeNull()
  await open()
  await open()
  expect(screen.queryByRole('menu')).toBeNull()
})

test('an entry that cannot be used does nothing', async () => {
  shown()
  await open()
  fireEvent.click(screen.getByText('Archive'))
  expect(archive).not.toHaveBeenCalled()
  expect(screen.getByRole('menu')).toBeTruthy()
})

test('a choice says whether it is chosen', async () => {
  render(<MenuButton label="Sort" items={() => [{ name: 'Newest', checked: true, run() {} }, { name: 'Name', checked: false, run() {} }]} />)
  await userEvent.click(screen.getByRole('button'))
  expect(screen.getAllByRole('menuitemcheckbox').map(entry => entry.getAttribute('aria-checked'))).toEqual(['true', 'false'])
})
