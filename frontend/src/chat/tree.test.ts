import { expect, test } from 'vitest'
import type { Message } from '../api/types'
import { message } from '../testing/chats'
import { childrenOf, leafBelow, pairsOf, pathTo, shownPairs, versionsOf } from './tree'

// q1 ─ a1 ─ q2 ─ a2
//    └ a1b      └ a2b
// q1b
const list: Message[] = [
  message('q1', null),
  message('a1', 'q1'),
  message('q2', 'a1'),
  message('a2', 'q2'),
  message('a1b', 'q1'),
  message('q1b', null),
  message('a2b', 'q2'),
]
const messages = new Map(list.map(item => [item.id, item]))
const children = childrenOf(list)

test('a branch is read from its end back to the first message', () => {
  expect(pathTo(messages, 'a2')).toEqual(['q1', 'a1', 'q2', 'a2'])
  expect(pathTo(messages, 'a1b')).toEqual(['q1', 'a1b'])
  expect(pathTo(messages, null)).toEqual([])
  expect(pathTo(messages, 'gone')).toEqual([])
})

test('versions stand in the same place of the chat', () => {
  expect(versionsOf(messages, children, 'a1b')).toEqual(['a1', 'a1b'])
  expect(versionsOf(messages, children, 'q1')).toEqual(['q1', 'q1b'])
  expect(versionsOf(messages, children, 'q2')).toEqual(['q2'])
})

test('showing a message goes on to the newest end below it', () => {
  expect(leafBelow(children, 'q1')).toBe('a1b')
  expect(leafBelow(children, 'a1')).toBe('a2b')
  expect(leafBelow(children, 'a2')).toBe('a2')
})

test('a branch is a list of questions with their replies, and either can be missing', () => {
  expect(pairsOf(messages, ['q1', 'a1', 'q2'])).toEqual([{ question: 'q1', reply: 'a1' }, { question: 'q2', reply: null }])
  expect(pairsOf(messages, ['a1', 'q1', 'q2', 'a2', 'a2b'])).toEqual([
    { question: null, reply: 'a1' },
    { question: 'q1', reply: null },
    { question: 'q2', reply: 'a2' },
    { question: null, reply: 'a2b' },
  ])
  expect(pairsOf(messages, [])).toEqual([])
})

test('the shown branch is the same list while a reply is written, and another one for another leaf', () => {
  const pairs = shownPairs({ messages, children, leaf: 'a2' })
  const written = new Map(messages).set('a2', message('a2', 'q2', { parts: [] }))
  expect(shownPairs({ messages: written, children, leaf: 'a2' })).toBe(pairs)
  expect(shownPairs({ messages, children, leaf: 'a2b' }).at(-1)).toEqual({ question: 'q2', reply: 'a2b' })
  expect(shownPairs({ messages, children, leaf: null })).toEqual([])
})
