import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, test, vi } from 'vitest'
import { askFor, confirm, Dialog, Questions } from './dialog'

test('a dialog has a name and closes on Esc', () => {
  const onClose = vi.fn()
  render(<Dialog title="Add a server" onClose={onClose}>Text</Dialog>)
  const dialog = screen.getByRole('dialog', { name: 'Add a server' })
  expect(fireEvent(dialog, new Event('cancel', { cancelable: true }))).toBe(false)
  expect(onClose).toHaveBeenCalledOnce()
})

test('a question from code is answered by its button', async () => {
  render(<Questions />)
  let answer: Promise<boolean>
  act(() => void (answer = confirm({ title: 'Delete 3 chats?', text: 'They cannot be brought back.', action: 'Delete', danger: true })))
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }))
  expect(await answer!).toBe(true)
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('leaving the question means no', async () => {
  render(<Questions />)
  let answer: Promise<boolean>
  act(() => void (answer = confirm({ title: 'Delete?', action: 'Delete' })))
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(await answer!).toBe(false)
})

test('a name is asked for with the old one in place, and an empty one is not taken', async () => {
  render(<Questions />)
  let answer: Promise<string | null>
  act(() => void (answer = askFor({ title: 'Rename chat', label: 'Name', value: 'Old', action: 'Save' })))
  const field = screen.getByLabelText<HTMLInputElement>('Name')
  expect(field.value).toBe('Old')
  await userEvent.clear(field)
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Save' }).disabled).toBe(true)
  await userEvent.type(field, ' New {Enter}')
  expect(await answer!).toBe('New')
})

test('two questions are asked one after the other', async () => {
  render(<Questions />)
  act(() => {
    void confirm({ title: 'First?', action: 'Yes' })
    void confirm({ title: 'Second?', action: 'Yes' })
  })
  expect(screen.getAllByRole('dialog')).toHaveLength(1)
  await userEvent.click(screen.getByRole('button', { name: 'Yes' }))
  expect(screen.getByRole('dialog', { name: 'Second?' })).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
})

function pressAt(dialog: HTMLElement, x: number, y: number) {
  dialog.getBoundingClientRect = () => new DOMRect(100, 100, 400, 200)
  fireEvent.mouseDown(dialog, { clientX: x, clientY: y })
}

test('a click beside a dialog closes it, one on its own scrollbar does not', () => {
  const onClose = vi.fn()
  render(<Dialog title="Skill" onClose={onClose}>Text</Dialog>)
  pressAt(screen.getByRole('dialog'), 495, 200)
  expect(onClose).not.toHaveBeenCalled()
  pressAt(screen.getByRole('dialog'), 20, 200)
  expect(onClose).toHaveBeenCalledOnce()
})

test('a click beside a dialog does not throw away what was written in it', async () => {
  const onClose = vi.fn()
  render(<Dialog title="New skill" onClose={onClose}><textarea aria-label="Text" /></Dialog>)
  await userEvent.type(screen.getByLabelText('Text'), 'Long')
  pressAt(screen.getByRole('dialog'), 20, 200)
  expect(onClose).not.toHaveBeenCalled()
})

test('Enter does what was asked for, but nothing is deleted by it', async () => {
  render(<Questions />)
  act(() => void confirm({ title: 'Restart?', action: 'Restart' }))
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Restart' }))
  await userEvent.keyboard('{Enter}')
  act(() => void confirm({ title: 'Delete?', action: 'Delete', danger: true }))
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }))
  await userEvent.keyboard('{Enter}')
  expect(screen.queryByRole('dialog')).toBeNull()
})
