import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { me } from '../core/me'
import { forgetAll, remember, remembered } from '../core/store'
import { message } from '../testing/chats'
import { signInAs } from '../testing/people'
import { settled, Stream, withServer } from '../testing/server'
import { answering, chatOf, forgetChats, freshChat, keepWatch, look, onAnswered, preload, seen, unseen } from './open'

const held = withServer()
let stop = () => {}
beforeEach(() => {
  signInAs()
  answering.set(new Map())
  unseen.set([])
  held.server.on('GET /runs', []).on('GET /chats/{chat_id}', { chat: { id: 'x', settings: {}, leaf_id: null }, messages: [], run_id: null })
})
afterEach(() => {
  stop()
  me.set(null)
  vi.useRealTimers()
})

test('a chat is the same object wherever it is asked for', () => {
  expect(chatOf('a')).toBe(chatOf('a'))
  expect(chatOf('a').state.get().phase).toBe('loading')
})

test('there is one new chat for each place, until it has a message', () => {
  const first = freshChat()
  expect(freshChat()).toBe(first)
  const inProject = freshChat({ project_id: 'p', temporary: false })
  expect(inProject).not.toBe(first)
  first.state.set(now => ({ ...now, phase: 'ready' }))
  expect(freshChat()).not.toBe(first)
  expect(freshChat({ project_id: 'p', temporary: false })).toBe(inProject)
})

test('the next person does not find what the last one had open', () => {
  const draft = freshChat()
  draft.composer.write('For my eyes only')
  const chat = chatOf('a')
  me.set(null)
  signInAs()
  expect(freshChat()).not.toBe(draft)
  expect(chatOf('a')).not.toBe(chat)
})

test('only the chats used last are kept, but never one that is on the page', async () => {
  const shown = chatOf('shown')
  shown.attach()
  const old = chatOf('old')
  await settled()
  for (let i = 0; i < 14; i++) chatOf(`n${i}`)
  expect(chatOf('shown')).toBe(shown)
  expect(chatOf('old')).not.toBe(old)
})

test('a deleted chat leaves nothing in this browser, and others stay', () => {
  const [gone, stays, draft] = [chatOf('a'), chatOf('b'), freshChat()]
  for (const name of ['draft.a', 'draft.b', 'draft.new', 'waiting.a', 'unsent.a', 'editing.a', 'width']) remember(name, 'x')
  unseen.set(['a', 'b'])
  forgetChats(['a', 'never-opened'])
  expect(chatOf('a')).not.toBe(gone)
  expect(chatOf('b')).toBe(stays)
  expect(remembered().toSorted()).toEqual(['draft.b', 'draft.new', 'unseen', 'width'])
  expect(unseen.get()).toEqual(['b'])
  forgetChats()
  expect(chatOf('b')).not.toBe(stays)
  expect(freshChat()).toBe(draft)
  expect(remembered().toSorted()).toEqual(['draft.new', 'unseen', 'width'])
})

test('hovering loads a chat once', async () => {
  preload('p1')
  preload('p1')
  await settled()
  preload('p1')
  expect(held.server.to('GET /chats/{chat_id}')).toHaveLength(1)
})

test('replies made elsewhere are watched until they are done, and marked as not seen', async () => {
  const heard = vi.fn()
  const forget = onAnswered(heard)
  held.server.on('GET /runs', [{ id: 'r', chat_id: 'far', waiting: true }])
  await look()
  expect([...answering.get()]).toEqual([['far', true]])
  held.server.on('GET /runs', [])
  await look()
  expect(answering.get().size).toBe(0)
  expect(unseen.get()).toEqual(['far'])
  expect(heard).toHaveBeenCalledExactlyOnceWith('far', null)
  seen('far')
  expect(unseen.get()).toEqual([])
  forget()
})

test('what another window asks is shown here too while it is answered, when its chat is on the page', async () => {
  stop = keepWatch()
  const other = new BroadcastChannel('podium')
  chatOf('hidden')
  const leave = chatOf('shown').attach()
  await settled()
  held.server.on('GET /runs/{run_id}/events', new Stream())
  held.server.on('GET /chats/{chat_id}', { chat: { id: 'shown', settings: {}, leaf_id: 'a' }, messages: [message('q', null), message('a', 'q', { status: 'running' })], run_id: 'r' })
  other.postMessage({ asked: 'hidden' })
  other.postMessage({ asked: 'shown' })
  await vi.waitFor(() => expect(chatOf('shown').state.get().run?.id).toBe('r'))
  expect(chatOf('shown').state.get().leaf).toBe('a')
  expect(chatOf('hidden').state.get().phase).toBe('loading')
  expect(unseen.get()).toEqual([])
  other.close()
  leave()
})

test('signing out forgets every open chat', async () => {
  stop = keepWatch()
  const before = chatOf('a')
  me.set(null)
  signInAs()
  expect(chatOf('a')).not.toBe(before)
})

test('there is no news of a chat that was deleted while it was answered', async () => {
  const heard = vi.fn()
  const forget = onAnswered(heard)
  held.server.on('GET /runs', [{ id: 'r', chat_id: 'gone', waiting: false }])
  await look()
  forgetChats(['gone'])
  held.server.on('GET /runs', [])
  await look()
  expect(heard).not.toHaveBeenCalled()
  expect(unseen.get()).toEqual([])
  forget()
})

test('what was typed a moment before signing out is saved before anything is cleared, not after', () => {
  const { composer } = freshChat()
  const leave = composer.mount(document.createElement('textarea'))
  composer.write('For my eyes only')
  me.set(null)
  forgetAll()
  leave()
  expect(remembered()).toEqual([])
})
