import { act, renderHook } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { createKept, createStore, forgetAll, recall, remember, useStore } from './store'

test('listeners hear about a change, and about nothing when the value stays the same', () => {
  const store = createStore(1)
  const heard = vi.fn()
  const stop = store.subscribe(heard)
  store.set(2)
  store.set(2)
  store.set(now => now + 1)
  expect(store.get()).toBe(3)
  expect(heard).toHaveBeenCalledTimes(2)
  stop()
  store.set(9)
  expect(heard).toHaveBeenCalledTimes(2)
})

test('a component is drawn again only when the part it reads changes', () => {
  const store = createStore({ name: 'a', count: 0 })
  const drawn = vi.fn()
  const { result } = renderHook(() => {
    drawn()
    return useStore(store, value => value.name)
  })
  act(() => store.set(now => ({ ...now, count: 1 })))
  expect(drawn).toHaveBeenCalledTimes(1)
  act(() => store.set(now => ({ ...now, name: 'b' })))
  expect(result.current).toBe('b')
})

test('a kept store starts with what it held the last time', () => {
  createKept('width', 200).set(300)
  expect(createKept('width', 200).get()).toBe(300)
})

test('something unreadable in the storage counts as nothing', () => {
  localStorage.setItem('podium.width', '{broken')
  expect(recall('width')).toBeUndefined()
  expect(createKept('width', 200).get()).toBe(200)
})

test('a full storage does not stop anything', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('full', 'QuotaExceededError')
  })
  expect(() => remember('draft', 'text')).not.toThrow()
})

test('when everything is forgotten, kept stores begin anew as well', () => {
  const width = createKept('width', 200)
  width.set(300)
  localStorage.setItem('other', 'stays')
  forgetAll()
  expect(width.get()).toBe(200)
  expect(createKept('width', 100).get()).toBe(100)
  expect(localStorage.getItem('other')).toBe('stays')
})

test('remembering undefined forgets', () => {
  remember('draft', 'text')
  remember('draft', undefined)
  expect(localStorage.getItem('podium.draft')).toBeNull()
})
