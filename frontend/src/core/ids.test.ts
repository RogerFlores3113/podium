import { afterEach, expect, test, vi } from 'vitest'
import { newId } from './ids'

afterEach(() => void vi.unstubAllGlobals())

const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/
const real = crypto
/** As on a page that is not reached over https. */
const withoutHttps = (random = (bytes: Uint8Array<ArrayBuffer>) => real.getRandomValues(bytes)) => vi.stubGlobal('crypto', { getRandomValues: random })

test('ids are version 4 UUIDs and differ', () => {
  const ids = Array.from({ length: 100 }, newId)
  expect(ids.filter(id => !V4.test(id))).toEqual([])
  expect(new Set(ids).size).toBe(100)
})

test('without https ids are version 4 UUIDs too, and differ', () => {
  withoutHttps()
  const ids = Array.from({ length: 500 }, newId)
  expect(ids.filter(id => !V4.test(id))).toEqual([])
  expect(new Set(ids).size).toBe(500)
})

test.each([
  [0, '00000000-0000-4000-8000-000000000000'],
  [255, 'ffffffff-ffff-4fff-bfff-ffffffffffff'],
])('without https an id has all its digits, also when every random byte is %i', (byte, id) => {
  withoutHttps(bytes => bytes.fill(byte))
  expect(newId()).toBe(id)
})
