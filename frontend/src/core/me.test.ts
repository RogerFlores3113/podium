import { renderHook } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import { signInAs, someone } from '../testing/people'
import { createOwn, me, useMe } from './me'

afterEach(() => me.set(null))

test('what belongs to a person is gone when they leave, and stays while only their settings change', () => {
  signInAs()
  const open = createOwn<string[]>([])
  open.set(['a letter'])
  signInAs(someone({ about: 'cook' }))
  expect(open.get()).toEqual(['a letter'])
  me.set(null)
  expect(open.get()).toEqual([])
})

test('a function can be kept as a value of its own', () => {
  const first = () => 1
  const held = createOwn<() => number>(first)
  held.set(() => () => 2)
  me.set(someone())
  me.set(null)
  expect(held.get()).toBe(first)
})

test('views for signed-in people refuse to be shown to nobody', () => {
  expect(() => renderHook(useMe)).toThrow('signed in')
  signInAs()
  const { result, unmount } = renderHook(useMe)
  expect(result.current.user_id).toBe('local')
  unmount()
})
