import { afterEach, expect, test, vi } from 'vitest'
import { message } from '../testing/chats'
import { Stream } from '../testing/server'
import { readFrames, withMessages, withoutMessages, withPart, withText, type Frame, type Tree } from './frames'
import { childrenOf } from './tree'

afterEach(() => void vi.useRealTimers())

const treeOf = (...list: ReturnType<typeof message>[]): Tree => ({ messages: new Map(list.map(item => [item.id, item])), children: childrenOf(list) })

test('events are read however they are cut on the way', async () => {
  const stream = new Stream()
  const seen: Frame[] = []
  const reading = (async () => {
    for await (const frame of readFrames(stream.open())) seen.push(frame)
  })()
  await stream.raw(': still here\n\ndata: {"type":"ti')
  await stream.raw('tle","chat_id":"c","title":"Käse"}\n\ndata: {"type":"end"}')
  expect(seen).toEqual([{ type: 'title', chat_id: 'c', title: 'Käse' }])
  await stream.raw('\n\n')
  await stream.end()
  await reading
  expect(seen.at(-1)).toEqual({ type: 'end' })
})

test('a line that says nothing for too long is given up', async () => {
  vi.useFakeTimers()
  const stream = new Stream()
  const reading = readFrames(stream.open()).next()
  const broken = expect(reading).rejects.toMatchObject({ kind: 'offline' })
  await vi.advanceTimersByTimeAsync(46_000)
  await broken
  expect(stream.closed).toBe(true)
})

test('text is added to its part, and only that message changes', () => {
  const tree = treeOf(message('q', null), message('a', 'q'))
  const next = withText(tree, 'a', 0, ' and more')
  expect(next.messages.get('a')!.parts[0]).toMatchObject({ text: 'Text of a and more' })
  expect(next.messages.get('q')).toBe(tree.messages.get('q'))
  expect(next.children).toBe(tree.children)
})

test('text for something that is not there changes nothing', () => {
  const tree = treeOf(message('a', null, { parts: [{ type: 'notice', kind: 'x', text: 'y' }] }))
  expect(withText(tree, 'a', 0, 'x')).toBe(tree)
  expect(withText(tree, 'a', 3, 'x')).toBe(tree)
  expect(withPart(tree, 'gone', 0, { type: 'text', text: '', step: 0 })).toBe(tree)
})

test('a part is added or replaced at its place', () => {
  const tree = withPart(treeOf(message('a', null, { parts: [] })), 'a', 0, { type: 'reasoning', text: 'Hm', ms: null, step: 0 })
  const next = withPart(tree, 'a', 0, { type: 'reasoning', text: 'Hm', ms: 900, step: 0 })
  expect(next.messages.get('a')!.parts).toEqual([{ type: 'reasoning', text: 'Hm', ms: 900, step: 0 }])
})

test('new messages find their place in the tree, and can be taken out again', () => {
  const tree = treeOf(message('q', null))
  const more = withMessages(tree, [message('a', 'q')])
  expect(more.children.get('q')).toEqual(['a'])
  const less = withoutMessages(more, ['a', 'never'])
  expect([...less.messages.keys()]).toEqual(['q'])
  expect(less.children.get('q')).toBeUndefined()
})
