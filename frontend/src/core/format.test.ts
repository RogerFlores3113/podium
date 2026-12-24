import { expect, test } from 'vitest'
import { ago, bytes, dayGroup, dollars, duration, many, short } from './format'

const now = new Date(2026, 11, 24, 0, 30).getTime() // half an hour after midnight
const before = (minutes: number) => new Date(now - minutes * 60_000).toISOString()

test('days change at midnight, not after 24 hours', () => {
  expect(dayGroup(before(10), now)).toBe('Today')
  expect(dayGroup(before(40), now)).toBe('Yesterday')
  expect(dayGroup(before(60 * 24 * 3), now)).toBe('Previous 7 days')
  expect(dayGroup(before(60 * 24 * 20), now)).toBe('Previous 30 days')
  expect(dayGroup(new Date(2026, 5, 2).toISOString(), now)).toBe('June')
  expect(dayGroup(new Date(2024, 5, 2).toISOString(), now)).toBe('June 2024')
  expect(dayGroup(new Date(now + 60_000).toISOString(), now)).toBe('Today')
})

test('a time is said the way people say it', () => {
  expect(ago(before(0), now)).toBe('just now')
  expect(ago(before(5), now)).toBe('5 minutes ago')
  expect(ago(before(40), now)).toBe('40 minutes ago')
  expect(ago(before(60 * 30), now)).toBe('2 days ago')
  expect(ago(new Date(2024, 0, 5, 12).toISOString(), now)).toBe('Jan 5, 2024')
})

test('durations, sizes, counts and money are short', () => {
  expect([200, 1_000, 6_400, 60_000, 125_000].map(duration)).toEqual(['a moment', '1 second', '6 seconds', '1 min', '2 min 5 s'])
  expect([0, 999, 1_500, 2_000_000, 3e12].map(bytes)).toEqual(['0 B', '999 B', '1.5 KB', '2 MB', '3 TB'])
  expect([950, 1_234, 128_000, 999_600, 1_050_000].map(short)).toEqual(['950', '1.2k', '128k', '1M', '1.1M'])
  expect([0, 0.004, 0.126, 12].map(dollars)).toEqual(['$0.00', 'under 1¢', '$0.13', '$12.00'])
  expect([many(1, 'file'), many(3, 'file'), many(0, 'reply', 'replies')]).toEqual(['1 file', '3 files', '0 replies'])
})
