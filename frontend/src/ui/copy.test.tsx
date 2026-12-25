import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { toasts } from '../core/toasts'
import { CopyButton, copyPicture, copyText, TickButton } from './copy'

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

/** What a browser has for this, and jsdom does not. */
function withPictures(answer: Response) {
  const png = new Blob(['png'], { type: 'image/png' })
  const drawImage = vi.fn()
  vi.stubGlobal('fetch', vi.fn(async () => answer))
  vi.stubGlobal('createImageBitmap', async (blob: Blob) => {
    if (!blob.type.startsWith('image/')) throw new DOMException('Not a picture', 'InvalidStateError')
    return { width: 3, height: 2 }
  })
  vi.stubGlobal('OffscreenCanvas', class {
    constructor(readonly width: number, readonly height: number) {}
    getContext = () => ({ drawImage })
    convertToBlob = async () => png
  })
  vi.stubGlobal('ClipboardItem', class {
    constructor(readonly items: Record<string, Promise<Blob>>) {}
  })
  const write = vi.fn(async ([item]: { items: Record<string, Promise<Blob>> }[]) => void (await item!.items['image/png']))
  vi.stubGlobal('navigator', { clipboard: { write } })
  return { write, drawImage, png }
}

test('a picture goes to the clipboard as a PNG, which is what other programs take', async () => {
  const { write, drawImage, png } = withPictures(new Response('webp', { headers: { 'Content-Type': 'image/webp' } }))
  expect(await copyPicture('/api/files/f1/content')).toBe(true)
  expect(fetch).toHaveBeenCalledWith('/api/files/f1/content')
  expect(drawImage).toHaveBeenCalledWith({ width: 3, height: 2 }, 0, 0)
  expect(await write.mock.calls[0]![0][0]!.items['image/png']).toBe(png)
})

test('a picture that is gone cannot be copied, and somebody says so', async () => {
  withPictures(new Response('{"error": {}}', { status: 404, headers: { 'Content-Type': 'application/json' } }))
  expect(await copyPicture('/api/files/f1/content')).toBe(false)
  expect(toasts.get().at(-1)).toMatchObject({ text: 'This picture could not be copied.', bad: true })
})
