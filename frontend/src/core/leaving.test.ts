import { renderHook } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { ApiError } from '../api/client'
import { settled } from '../testing/server'
import { leaving, takeAway, useStaying } from './leaving'
import { dismiss, toasts } from './toasts'

const items = [{ id: 'a' }, { id: 'b' }]
const shown = () => renderHook(() => useStaying(items)).result.current
beforeEach(() => {
  leaving.set(new Set())
  toasts.set([])
})

test('something that was deleted is gone from lists at once, and from the server when the message ends', async () => {
  const remove = vi.fn(async () => {})
  takeAway({ ids: ['a'], words: 'Deleted.', remove })
  expect(shown()).toEqual([{ id: 'b' }])
  expect(remove).not.toHaveBeenCalled()
  dismiss(toasts.get()[0]!.id)
  await settled()
  expect(remove).toHaveBeenCalledOnce()
  expect(shown()).toEqual([{ id: 'b' }])
})

test('Undo brings it back, and the server never hears of it', () => {
  const remove = vi.fn(async () => {})
  takeAway({ ids: ['a'], words: 'Deleted.', remove })
  dismiss(toasts.get()[0]!.id, true)
  expect(shown()).toEqual(items)
  expect(remove).not.toHaveBeenCalled()
})

test('what could not be deleted comes back, with the reason', async () => {
  takeAway({ ids: ['a'], words: 'Deleted.', remove: () => Promise.reject(new ApiError(500, 'internal', 'The disk is full.')) })
  dismiss(toasts.get()[0]!.id)
  await settled()
  expect(shown()).toEqual(items)
  expect(toasts.get()).toMatchObject([{ text: 'The disk is full.', bad: true }])
})

test('a list that is not there yet is not empty', () => {
  expect(renderHook(() => useStaying(undefined)).result.current).toBeUndefined()
})
