import { act, fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, expect, test, vi } from 'vitest'
import { KeptField, Segments, Select, Switch, TextField } from './fields'

afterEach(() => void vi.useRealTimers())

test('a field is tied to its name, its hint and its problem', () => {
  const { rerender } = render(<TextField label="Key" value="" onChange={() => {}} hint="Starts with sk-" />)
  expect(screen.getByLabelText('Key').getAttribute('aria-invalid')).toBeNull()
  expect(screen.getByText('Starts with sk-')).toBeTruthy()
  rerender(<TextField label="Key" value="" onChange={() => {}} hint="Starts with sk-" problem="This key was refused." />)
  const field = screen.getByLabelText('Key')
  expect(field.getAttribute('aria-invalid')).toBe('true')
  expect(document.getElementById(field.getAttribute('aria-describedby')!)!.textContent).toBe('This key was refused.')
})

test('a kept field saves once after the last key, and says so', async () => {
  vi.useFakeTimers()
  const onSave = vi.fn()
  render(<KeptField label="About you" value="" onSave={onSave} />)
  const field = screen.getByLabelText('About you')
  fireEvent.change(field, { target: { value: 'C' } })
  act(() => void vi.advanceTimersByTime(300))
  fireEvent.change(field, { target: { value: 'Cook' } })
  expect(onSave).not.toHaveBeenCalled()
  await act(async () => void vi.advanceTimersByTime(800))
  expect(onSave.mock.calls).toEqual([['Cook']])
  expect(screen.getByText('Saved.')).toBeTruthy()
  fireEvent.blur(field)
  expect(onSave).toHaveBeenCalledOnce()
})

test('leaving a kept field, or the page it is on, saves at once', () => {
  const onSave = vi.fn()
  const { unmount } = render(<KeptField label="About" value="" onSave={onSave} />)
  fireEvent.change(screen.getByLabelText('About'), { target: { value: 'x' } })
  fireEvent.blur(screen.getByLabelText('About'))
  expect(onSave).toHaveBeenLastCalledWith('x')
  fireEvent.change(screen.getByLabelText('About'), { target: { value: 'xy' } })
  unmount()
  expect(onSave).toHaveBeenLastCalledWith('xy')
})

test('a kept field follows a change from elsewhere, but not while someone types', () => {
  const { rerender } = render(<KeptField label="About" value="one" onSave={() => {}} />)
  rerender(<KeptField label="About" value="two" onSave={() => {}} />)
  const field = screen.getByLabelText<HTMLInputElement>('About')
  expect(field.value).toBe('two')
  fireEvent.change(field, { target: { value: 'mine' } })
  rerender(<KeptField label="About" value="three" onSave={() => {}} />)
  expect(field.value).toBe('mine')
})

test('switches, choices and segments say what they are set to', async () => {
  type Size = 'small' | 'large'
  const Form = () => {
    const [on, setOn] = useState(false)
    const [size, setSize] = useState<Size>('small')
    const sizes = [{ value: 'small', name: 'Small' }, { value: 'large', name: 'Large' }] as const
    return (
      <>
        <Switch label="Memory" on={on} onChange={setOn} />
        <Select<Size> label="Size list" value={size} options={sizes} onChange={setSize} />
        <Segments<Size> label="Size" value={size} options={sizes} onChange={setSize} />
      </>
    )
  }
  render(<Form />)
  const memory = screen.getByRole('switch', { name: 'Memory' })
  await userEvent.click(memory)
  expect(memory.getAttribute('aria-checked')).toBe('true')
  await userEvent.click(screen.getByRole('radio', { name: 'Large' }))
  expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Size list' }).value).toBe('large')
})
