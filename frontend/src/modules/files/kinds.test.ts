import { expect, test, vi } from 'vitest'
import { fileOut } from '../../testing/files'
import { about, endingOf, isCalled, partOf } from './kinds'

test('a file is described by its type, its pages, its size and its age', () => {
  vi.setSystemTime('2026-12-26T10:00:00Z')
  expect(about(fileOut())).toBe('PDF · 12 pages · 340 KB · 2 days ago')
  expect(about(fileOut({ name: 'notes', kind: 'text', page_count: null, size: 12 }))).toBe('Text · 12 B · 2 days ago')
  vi.useRealTimers()
})

test('the ending of a name is what stands after its last dot', () => {
  expect(endingOf('Archive.tar.GZ')).toBe('gz')
  expect(endingOf('README')).toBe('')
  expect(endingOf('a. long sentence with a dot')).toBe('')
})

test('a message refers to a file with what is needed to show it', () => {
  expect(partOf(fileOut())).toEqual({ type: 'file', file_id: 'f1', name: 'report.pdf', mime: 'application/pdf', kind: 'pdf', size: 340_000 })
})

test('a name is found in whatever letters it is written, also where a Mac writes one letter as two signs', () => {
  const cafe = fileOut({ name: 'Café menu.pdf' })
  expect([isCalled(cafe, ' CAFÉ '), isCalled(cafe, 'cafe\u0301'), isCalled(cafe, 'tea')]).toEqual([true, true, false])
})
