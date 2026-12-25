import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { endToasts, toast } from '../core/toasts'
import { Button, IconButton } from './button'
import { Guard } from './guard'
import { Nothing, Page, Problem, Row, Rows, Section } from './page'
import { place } from './place'
import { Tips } from './tips'
import { Toasts } from './toasts'

beforeEach(() => void vi.useFakeTimers())
afterEach(() => {
  act(endToasts)
  vi.useRealTimers()
})

test('a message leaves by itself, but not while the mouse is on it', () => {
  render(<Toasts />)
  act(() => void toast('Copied'))
  fireEvent.pointerEnter(screen.getByText('Copied').parentElement!)
  act(() => void vi.advanceTimersByTime(60_000))
  expect(screen.getByText('Copied')).toBeTruthy()
  fireEvent.pointerLeave(screen.getByText('Copied').parentElement!)
  act(() => void vi.advanceTimersByTime(6_000))
  expect(screen.queryByText('Copied')).toBeNull()
})

test('a message with an action stays longer and runs it once', () => {
  render(<Toasts />)
  const undo = vi.fn()
  act(() => void toast('Deleted', { action: { name: 'Undo', run: undo } }))
  act(() => void vi.advanceTimersByTime(6_000))
  fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
  expect(undo).toHaveBeenCalledOnce()
  expect(screen.queryByText('Deleted')).toBeNull()
})

test('the focus goes back to where it was when a message leaves with it', () => {
  render(<><Button>Rename</Button><Toasts /></>)
  act(() => void toast('Deleted', { action: { name: 'Undo', run: () => {} } }))
  const before = screen.getByRole('button', { name: 'Rename' })
  act(() => before.focus())
  act(() => screen.getByRole('button', { name: 'Undo' }).focus())
  fireEvent.click(screen.getByRole('button', { name: 'Undo' }))
  expect(document.activeElement).toBe(before)
})

test('an icon says what it does, after a moment', () => {
  render(<><IconButton icon="copy" label="Copy" onClick={() => {}} /><Tips /></>)
  const button = screen.getByRole('button', { name: 'Copy' })
  fireEvent.pointerOver(button)
  expect(document.querySelector('.tip')!.textContent).toBe('')
  act(() => void vi.advanceTimersByTime(500))
  expect(document.querySelector('.tip')!.textContent).toBe('Copy')
})

test('a busy button cannot be pressed twice', () => {
  const press = vi.fn()
  render(<Button busy onClick={press}>Save</Button>)
  fireEvent.click(screen.getByRole('button'))
  expect(press).not.toHaveBeenCalled()
})

test('a piece that breaks leaves the rest of the window alone, and can come back', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const Broken = ({ now }: { now: boolean }) => {
    if (now) throw new Error('no')
    return <p>Fine</p>
  }
  const window = (now: boolean, retry: number) => <><p>Rest</p><Guard fallback="Could not be shown." retry={retry}><Broken now={now} /></Guard></>
  const { rerender } = render(window(true, 1))
  expect(screen.getByText('Rest')).toBeTruthy()
  expect(screen.getByText('Could not be shown.')).toBeTruthy()
  rerender(window(false, 2))
  expect(screen.getByText('Fine')).toBeTruthy()
})

test('pages are built from titles, sections and rows', () => {
  const again = vi.fn()
  render(
    <Page title="Files" action={<Button>Add</Button>}>
      <Section title="Yours" note="Kept on this computer.">
        <Rows label="Files"><Row item title="a.pdf" note="2 pages">x</Row></Rows>
        <Nothing action={<Button>Add a file</Button>}>No files yet.</Nothing>
        <Problem error="It broke." again={again} />
      </Section>
    </Page>,
  )
  expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Files')
  expect(screen.getByRole('listitem').textContent).toContain('a.pdf')
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
  expect(again).toHaveBeenCalledOnce()
})

test('a box goes above its button when there is no room below, and never leaves the window', () => {
  const box = document.createElement('div')
  Object.defineProperties(box, { offsetHeight: { value: 300 }, offsetWidth: { value: 200 } })
  const at = (left: number, top: number) => new DOMRect(left, top, 40, 30)
  place(box, at(10, 20))
  expect([box.style.top, box.style.left]).toEqual(['56px', '10px'])
  place(box, at(innerWidth - 20, innerHeight - 40))
  expect(box.style.top).toBe('auto')
  expect(box.style.bottom).toBe('46px')
  expect(parseFloat(box.style.left)).toBe(innerWidth - 200 - 8)
  place(box, at(300, 20), { align: 'end' })
  expect(box.style.left).toBe('140px')
})
