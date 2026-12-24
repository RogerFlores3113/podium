import { afterEach, expect, test, vi } from 'vitest'
import { dismiss, endToasts, toast, toasts } from './toasts'

afterEach(endToasts)
const texts = () => toasts.get().map(item => item.text)

test('using the action runs it, and nothing else happens afterwards', () => {
  const [undo, onEnd] = [vi.fn(), vi.fn()]
  const id = toast('Deleted', { action: { name: 'Undo', run: undo }, onEnd })
  dismiss(id, true)
  dismiss(id)
  expect(undo).toHaveBeenCalledOnce()
  expect(onEnd).not.toHaveBeenCalled()
})

test('a message that is pushed out by newer ones ends properly', () => {
  const onEnd = vi.fn()
  toast('1', { onEnd })
  for (const text of ['2', '3', '4']) toast(text)
  expect(texts()).toEqual(['2', '3', '4'])
  expect(onEnd).toHaveBeenCalledOnce()
})

test('closing the window ends all of them', () => {
  const onEnd = vi.fn()
  toast('1', { onEnd })
  toast('2', { onEnd })
  endToasts()
  expect(texts()).toEqual([])
  expect(onEnd).toHaveBeenCalledTimes(2)
})
