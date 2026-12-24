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

test('the same words again take the place of the first ones, unless something can still be done there', () => {
  const undo = { name: 'Undo', run: vi.fn() }
  toast('Send again in a moment.')
  toast('Deleted', { action: undo })
  toast('Send again in a moment.')
  expect(texts()).toEqual(['Deleted', 'Send again in a moment.'])
  toast('Deleted', { action: undo })
  expect(texts()).toEqual(['Deleted', 'Send again in a moment.', 'Deleted'])
})
