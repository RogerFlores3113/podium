import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { Questions } from './dialog'
import { changesIn, useWayOut } from './save-changes'

test('only fields with another value count as changes', () => {
  expect(changesIn({ name: 'tea', text: 'Hot' }, { name: 'tea', text: 'Cold' })).toEqual({ text: 'Cold' })
  expect(changesIn({ name: 'tea' }, { name: 'tea' })).toEqual({})
})

function Form({ isChanged, close }: { isChanged: boolean; close: () => void }) {
  const { form, leave } = useWayOut(isChanged, close)
  return (
    <>
      <form ref={form}>
        <input aria-label="Text" />
        <button type="button" onClick={leave}>
          Leave
        </button>
      </form>
      <Questions />
    </>
  )
}

test('a form without changes is left at once, with Esc too', () => {
  const close = vi.fn()
  render(<Form isChanged={false} close={close} />)
  fireEvent.click(screen.getByText('Leave'))
  // Not cancelled, the key would reach the browser, which closes the dialog by itself.
  expect(fireEvent.keyDown(screen.getByLabelText('Text'), { key: 'Escape' })).toBe(false)
  expect(close).toHaveBeenCalledTimes(2)
})

test('a form with changes is left only after a yes, and Esc that ends a composed word is not meant for it', async () => {
  const close = vi.fn()
  render(<Form isChanged close={close} />)
  fireEvent.keyDown(screen.getByLabelText('Text'), { key: 'Escape', isComposing: true })
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.keyDown(screen.getByLabelText('Text'), { key: 'Escape' })
  fireEvent.click(await screen.findByRole('button', { name: 'Close without saving' }))
  await vi.waitFor(() => expect(close).toHaveBeenCalledOnce())
})
