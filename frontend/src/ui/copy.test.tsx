import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { toasts } from '../core/toasts'
import { CopyButton, copyText, TickButton } from './copy'

const writeText = vi.fn<(text: string) => Promise<void>>()
beforeEach(() => {
  writeText.mockReset().mockResolvedValue()
  vi.stubGlobal('navigator', { clipboard: { writeText } })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  toasts.set([])
})
const names = () => screen.getAllByRole('button').map(button => button.getAttribute('aria-label'))
const press = () => act(async () => void fireEvent.click(screen.getByRole('button')))

test('text goes to the clipboard as it is', async () => {
  expect(await copyText(' a\n\n**b** ')).toBe(true)
  expect(writeText).toHaveBeenCalledWith(' a\n\n**b** ')
  expect(toasts.get()).toEqual([])
})

test('when the browser does not allow copying, the person is told', async () => {
  writeText.mockRejectedValue(new DOMException('No.', 'NotAllowedError'))
  expect(await copyText('a')).toBe(false)
  expect(toasts.get()).toMatchObject([{ text: 'Your browser did not allow copying.', bad: true }])
})

test('a page without a secure connection has no clipboard, and says that copying did not work', async () => {
  vi.stubGlobal('navigator', {})
  expect(await copyText('a')).toBe(false)
  expect(toasts.get()).toHaveLength(1)
})

test('a copy button takes the text of this moment, and shows for a moment that it worked', async () => {
  vi.useFakeTimers()
  let text = 'old'
  render(<CopyButton text={() => text} label="Copy the code" />)
  text = 'new'
  await press()
  expect(writeText).toHaveBeenCalledWith('new')
  expect(names()).toEqual(['Copied'])
  act(() => vi.advanceTimersByTime(2000))
  expect(names()).toEqual(['Copy the code'])
})

test('a button shows no tick when nothing was done', async () => {
  writeText.mockRejectedValue(new DOMException('No.', 'NotAllowedError'))
  render(<><CopyButton text={() => 'a'} /><TickButton icon="edit" label="Edit" run={() => {}} /></>)
  for (const button of screen.getAllByRole('button')) await act(async () => void fireEvent.click(button))
  expect(names()).toEqual(['Copy', 'Edit'])
})
