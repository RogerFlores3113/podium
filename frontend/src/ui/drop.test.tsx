import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { transfer } from '../testing/files'
import { refuseStrayFiles, useDrop } from './drop'

const FILES = { dataTransfer: transfer({ files: [new File([''], 'a.txt')] }) }

function Place({ take, type }: { take: ((data: DataTransfer) => void) | null; type?: string }) {
  const { isOver, events } = useDrop(take, type)
  return (
    <div data-testid="place" {...events}>
      <p>{isOver ? 'Over it' : 'Empty'}</p>
    </div>
  )
}

test('a place shows that files are above it, and gets them', () => {
  const take = vi.fn()
  render(<Place take={take} />)
  const place = screen.getByTestId('place')
  fireEvent.dragOver(place, FILES)
  expect(screen.getByText('Over it')).toBeTruthy()
  fireEvent.dragLeave(place, { relatedTarget: screen.getByText('Over it') }) // still inside
  expect(screen.getByText('Over it')).toBeTruthy()
  fireEvent.dragLeave(place, { relatedTarget: document.body })
  expect(screen.getByText('Empty')).toBeTruthy()
  expect(fireEvent.drop(place, FILES)).toBe(false) // the browser does not open the file
  expect(take).toHaveBeenCalledWith(FILES.dataTransfer)
})

test('dragged text and places that take nothing are left to the browser', () => {
  const take = vi.fn()
  const { rerender } = render(<Place take={take} />)
  expect(fireEvent.drop(screen.getByTestId('place'), { dataTransfer: transfer({ texts: { 'text/plain': 'Hey' } }) })).toBe(true)
  rerender(<Place take={null} />)
  expect(fireEvent.drop(screen.getByTestId('place'), FILES)).toBe(true)
  expect(take).not.toHaveBeenCalled()
})

test('a place for something else than files takes that and no files', () => {
  const take = vi.fn()
  render(<Place take={take} type="text/plain" />)
  expect(fireEvent.drop(screen.getByTestId('place'), FILES)).toBe(true)
  expect(take).not.toHaveBeenCalled()
  expect(fireEvent.drop(screen.getByTestId('place'), { dataTransfer: transfer({ texts: { 'text/plain': 'Hey' } }) })).toBe(false)
  expect(take).toHaveBeenCalledOnce()
})

test('a file that misses its place does not replace the page, until nobody listens any more', () => {
  const stop = refuseStrayFiles()
  expect(fireEvent.dragOver(document.body, FILES)).toBe(false)
  expect(fireEvent.drop(document.body, FILES)).toBe(false)
  expect(fireEvent.drop(document.body, { dataTransfer: transfer({ texts: { 'text/plain': 'Hey' } }) })).toBe(true)
  stop()
  expect(fireEvent.drop(document.body, FILES)).toBe(true)
})
