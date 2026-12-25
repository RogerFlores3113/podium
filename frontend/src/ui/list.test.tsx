import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { useList } from './list'

const chosen = vi.fn()
function Picker({ names }: { names: string[] }) {
  const items = names.map(id => ({ id }))
  const list = useList(items, item => chosen(item.id))
  return (
    <>
      <input aria-label="Find" {...list.input} />
      <ul {...list.list}>{items.map(item => <li key={item.id} {...list.option(item)}>{item.id}</li>)}</ul>
    </>
  )
}
const marked = () => screen.getAllByRole('option').find(option => option.getAttribute('aria-selected') === 'true')?.textContent
const press = (key: string) => fireEvent.keyDown(screen.getByLabelText('Find'), { key })

test('arrows move through the list and round its ends, Enter chooses', () => {
  render(<Picker names={['a', 'b', 'c']} />)
  expect(marked()).toBe('a')
  press('ArrowDown')
  expect(marked()).toBe('b')
  press('ArrowUp')
  press('ArrowUp')
  expect(marked()).toBe('c')
  press('Enter')
  expect(chosen).toHaveBeenLastCalledWith('c')
  expect(screen.getByLabelText('Find').getAttribute('aria-activedescendant')).toBe(screen.getByText('c').id)
})

test('when the marked line is filtered away, the first one is marked', () => {
  const { rerender } = render(<Picker names={['a', 'b']} />)
  press('ArrowDown')
  rerender(<Picker names={['a', 'x']} />)
  expect(marked()).toBe('a')
})

test('an empty list takes no key', () => {
  render(<Picker names={[]} />)
  expect(press('Enter')).toBe(true)
  expect(screen.getByLabelText('Find').getAttribute('aria-activedescendant')).toBeNull()
})

test('a click chooses the line under the mouse', () => {
  render(<Picker names={['a', 'b']} />)
  fireEvent.click(screen.getByText('b'))
  expect(chosen).toHaveBeenLastCalledWith('b')
})
