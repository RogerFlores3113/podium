import { expect, test } from 'vitest'
import type { Message } from '../../api/types'
import { message } from '../../testing/chats'
import { columnsOf } from './columns'

const from = (id: string, model: string, created_at: string): Message => {
  const plain = message(id, 'q1')
  return { ...plain, created_at, model: { ...plain.model!, id: model, name: model } }
}
const messages = (...all: Message[]) => new Map(all.map(one => [one.id, one]))
const NOON = '2026-12-24T12:00:00Z'
const LATER = '2026-12-24T12:05:00Z'

test('replies asked for at the same moment stand side by side', () => {
  const all = messages(from('r1', 'fast', NOON), from('r2', 'slow', NOON))
  expect(columnsOf(all, ['r1', 'r2'])).toEqual(['r1', 'r2'])
})

test('trying again with one model does not make a comparison', () => {
  const all = messages(from('r1', 'fast', NOON), from('r2', 'slow', LATER))
  expect(columnsOf(all, ['r1', 'r2'])).toEqual([])
  expect(columnsOf(all, ['r1'])).toEqual([])
  expect(columnsOf(new Map(), ['gone'])).toEqual([])
})

test('a model that tried again stands there with its newest reply', () => {
  const all = messages(from('r1', 'fast', NOON), from('r2', 'slow', NOON), from('r3', 'slow', LATER), from('r4', 'other', LATER))
  expect(columnsOf(all, ['r1', 'r2', 'r3', 'r4'])).toEqual(['r1', 'r3'])
})
