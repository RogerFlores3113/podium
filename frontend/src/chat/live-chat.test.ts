import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { dataOf, forgetEverything, knownData } from '../api/data'
import type { Connection, Message, ToolPart, UserPart } from '../api/types'
import { modules } from '../core/registry'
import { chat, message, MODEL } from '../testing/chats'
import { signInAs, someone } from '../testing/people'
import { refusal, settled, Stream, withServer, type Asked } from '../testing/server'
import type { Frame } from './frames'
import { LiveChat } from './live-chat'

const held = withServer()
const connection = {
  id: 'conn',
  name: 'Test',
  enabled: true,
  models: [{ id: 'fast-1', name: 'Fast 1', kind: 'chat' }, { id: 'big-1', name: 'Big 1', kind: 'chat' }],
} as unknown as Connection
const words = (text: string): UserPart[] => [{ type: 'text', text, step: 0 }]
const NEW = { project_id: null, temporary: false }

let stream: Stream
beforeEach(async () => {
  signInAs(someone({ default_model: MODEL }))
  modules.set([])
  forgetEverything()
  stream = new Stream()
  held.server.on('GET /connections', [connection]).on('POST /runs', stream).on('GET /chats', { pinned: [], chats: [chat('other')], more: false })
  await dataOf('GET /connections')
  // Text is shown on the next frame. In tests that is at once.
  vi.stubGlobal('requestAnimationFrame', (next: () => void) => setTimeout(next, 0))
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
})
afterEach(() => void vi.useRealTimers())

function fresh(): LiveChat {
  const live = new LiveChat('c1', NEW)
  live.attach()
  live.composer.settle([{ key: 'conn/fast-1', ref: MODEL, info: connection.models[0]!, connection }])
  return live
}
const sent = (at = 0): Asked['body'] => held.server.to('POST /runs')[at]!.body
const path = (live: LiveChat) => [...live.state.get().messages.values()]
const lastText = (live: LiveChat) => path(live).at(-1)!.parts.map(part => ('text' in part ? part.text : part.type)).join('|')

/** What the server says first: the question and the empty reply. */
function snapshot(at = 0, more: Partial<Message> = {}): Frame {
  const { message: question, replies, parent_id } = sent(at)
  return {
    type: 'snapshot',
    run_id: `run${at}`,
    chat_id: 'c1',
    title: 'Hello there',
    messages: [
      ...(question ? [message(question.id, parent_id, { role: 'user', parts: question.parts })] : []),
      ...replies.map((reply: { id: string }) => message(reply.id, question?.id ?? parent_id, { role: 'assistant', status: 'running', parts: [], ...more })),
    ],
  }
}
const finished = (at = 0, more: Partial<Message> = {}): Frame => ({
  type: 'message',
  message: message(sent(at).replies[0].id, sent(at).message?.id ?? sent(at).parent_id, { role: 'assistant', parts: words('Hello!'), ...more }),
})

test('a sent message and the empty reply are there before the server answers', () => {
  const live = fresh()
  live.send(words('Hello there'))
  const { chat: now, run, leaf, phase, asked } = live.state.get()
  expect(path(live).map(item => [item.role, item.status])).toEqual([['user', 'complete'], ['assistant', 'running']])
  expect(path(live)[1]!.model).toMatchObject({ name: 'Fast 1', connection: 'Test' })
  expect([now!.title, phase, run!.id]).toEqual(['Hello there', 'ready', null])
  expect([asked, leaf]).toEqual(path(live).map(item => item.id))
})

test('text arrives, the reply is finished, and the box is free before the chat has its name', async () => {
  const live = fresh()
  live.send(words('Hello there'))
  await settled()
  expect(sent()).toMatchObject({ chat_id: 'c1', chat: NEW, parent_id: null, replies: [{ model: MODEL, effort: null }] })
  const id = sent().replies[0].id
  await stream.send(snapshot(), { type: 'part', id, index: 0, part: { type: 'text', text: 'Hel', step: 0 } }, { type: 'text', id, index: 0, text: 'lo' })
  await vi.waitFor(() => expect(lastText(live)).toBe('Hello'))
  await stream.send(finished())
  expect(live.state.get().run).toBeNull()
  expect(lastText(live)).toBe('Hello!')
  await stream.send({ type: 'title', chat_id: 'c1', title: 'A greeting' }, { type: 'end' })
  expect(live.state.get().chat!.title).toBe('A greeting')
})

test('text that is held back for an even pace is shown before anything that follows it', async () => {
  vi.stubGlobal('requestAnimationFrame', () => 1)
  const live = fresh()
  live.send(words('Hi'))
  await settled()
  const id = sent().replies[0].id
  await stream.send(snapshot(), { type: 'part', id, index: 0, part: { type: 'text', text: 'A', step: 0 } }, { type: 'text', id, index: 0, text: 'B' })
  expect(lastText(live)).toBe('A')
  await stream.send({ type: 'part', id, index: 1, part: { type: 'notice', kind: 'x', text: 'C' } })
  expect(lastText(live)).toBe('AB|C')
})

test('a broken line is connected again, and the snapshot brings what was missed', async () => {
  const live = fresh()
  live.send(words('Hi'))
  await settled()
  await stream.send(snapshot())
  const second = new Stream()
  held.server.on('GET /runs/{run_id}/events', second)
  stream.break()
  await settled()
  expect(live.state.get().run!.lost).toBe(true)
  await vi.waitFor(() => expect(held.server.to('GET /runs/{run_id}/events')).toHaveLength(1))
  await second.send(snapshot(0, { parts: words('All of it') }))
  expect(live.state.get().run).toMatchObject({ id: 'run0', lost: false })
  expect(lastText(live)).toBe('All of it')
})

test('when the run is over by then, the chat is loaded with its result', async () => {
  const live = fresh()
  live.send(words('Hi'))
  await settled()
  await stream.send(snapshot())
  const reply = (finished() as { message: Message }).message
  held.server.on('GET /runs/{run_id}/events', () => refusal(404, 'not_found', 'Gone')).on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: reply.id }), messages: [message(sent().message.id, null, { role: 'user' }), reply], run_id: null })
  stream.break()
  await vi.waitFor(() => expect(live.state.get().run).toBeNull())
  await vi.waitFor(() => expect(lastText(live)).toBe('Hello!'))
})

test('while Podium does not answer it keeps trying with the same ids', async () => {
  let tries = 0
  held.server.on('POST /runs', () => {
    if (++tries < 3) throw new TypeError('Failed to fetch')
    return stream
  })
  const live = fresh()
  live.send(words('Hi'))
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(3), 3000)
  expect(sent(2)).toEqual(sent(0))
  await stream.send(snapshot(2))
  expect(live.state.get().run).toMatchObject({ id: 'run2', lost: false })
})

test('stopping while nobody answers gives the text back', async () => {
  held.server.on('POST /runs', () => {
    throw new TypeError('Failed to fetch')
  })
  const live = fresh()
  live.send(words('My long question'))
  await vi.waitFor(() => expect(live.state.get().run!.lost).toBe(true))
  live.stop()
  await vi.waitFor(() => expect(live.state.get().run).toBeNull())
  expect(live.state.get()).toMatchObject({ phase: 'new', chat: null, leaf: null, problem: null })
  expect(live.composer.text()).toBe('My long question')
})

test('a refused message goes back into the box, with the reason', async () => {
  held.server.on('POST /runs', () => refusal(404, 'not_found', 'This connection is gone.'))
  const live = fresh()
  live.send(words('Hi'))
  await vi.waitFor(() => expect(live.state.get().problem).toBe('This connection is gone.'))
  expect(path(live)).toEqual([])
  expect(live.composer.text()).toBe('Hi')
  expect(knownData('GET /chats')).toBeUndefined()
})

test('when something else is in the box by then, the refused message waits above it', async () => {
  held.server.on('POST /runs', () => refusal(400, 'invalid', 'No.'))
  const live = fresh()
  live.send(words('First'))
  live.composer.write('Second')
  await vi.waitFor(() => expect(live.state.get().waiting).toHaveLength(1))
  expect(live.state.get().waiting[0]).toMatchObject({ parts: words('First'), held: true })
  expect(live.composer.text()).toBe('Second')
})

test('stop reaches the server, also when it was pressed before the server knew of the run', async () => {
  held.server.on('POST /runs/{run_id}/stop', null)
  const live = fresh()
  live.send(words('Hi'))
  live.stop()
  await settled()
  expect(held.server.to('POST /runs/{run_id}/stop')).toHaveLength(0)
  await stream.send(snapshot())
  expect(held.server.to('POST /runs/{run_id}/stop')[0]!.path).toBe('/api/runs/run0/stop')
  await stream.send(finished(0, { status: 'stopped' }), { type: 'end' })
  expect(live.state.get().run).toBeNull()
})

test('a message sent during a reply waits and goes out by itself', async () => {
  const live = fresh()
  live.send(words('One'))
  await settled()
  await stream.send(snapshot())
  live.send(words('Two'))
  expect(live.state.get().waiting).toHaveLength(1)
  await stream.send(finished())
  expect(live.state.get().waiting).toHaveLength(0)
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(2))
  expect(sent(1)).toMatchObject({ parent_id: sent(0).replies[0].id, message: { parts: words('Two') } })
})

test('after a stop or a failure what waits is held until the person says so', async () => {
  const live = fresh()
  live.send(words('One'))
  await settled()
  await stream.send(snapshot())
  live.send(words('Two'))
  await stream.send(finished(0, { status: 'error' }))
  expect(live.state.get().waiting).toMatchObject([{ held: true }])
  expect(new LiveChat('c1').state.get().waiting).toMatchObject([{ parts: words('Two'), held: true }])
  live.sendWaiting(live.state.get().waiting[0]!.id)
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(2))
  expect(new LiveChat('c1').state.get().waiting).toEqual([])
})

test('sending now stops the reply and goes first', async () => {
  held.server.on('POST /runs/{run_id}/stop', null)
  const live = fresh()
  live.send(words('One'))
  await settled()
  await stream.send(snapshot())
  live.send(words('Later'))
  live.send(words('Now'), 'now')
  expect(live.state.get().run!.stopping).toBe(true)
  await stream.send(finished(0, { status: 'stopped' }))
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(2))
  expect(sent(1).message.parts).toEqual(words('Now'))
  expect(live.state.get().waiting).toMatchObject([{ parts: words('Later'), held: true }])
})

test('another try keeps the question and uses the same model, or the ones that were asked for', async () => {
  const live = await loaded()
  live.again('a1')
  await settled()
  expect(sent()).toMatchObject({ parent_id: 'q1', message: null, replies: [{ model: MODEL }] })
  expect(live.state.get().children.get('q1')).toHaveLength(2)
  await stream.send(snapshot(), finished())
  live.again('a1', [{ model: { ...MODEL, model_id: 'big-1' }, effort: 'high' }, { model: MODEL, effort: null }])
  await settled()
  expect(sent(1).replies.map((reply: { model: { model_id: string }; effort: string }) => [reply.model.model_id, reply.effort])).toEqual([['big-1', 'high'], ['fast-1', null]])
})

test('an edit makes a new branch, and comes back into the edit box when it is refused', async () => {
  const live = await loaded()
  live.startEditing('q2')
  expect(live.state.get().editing).toMatchObject({ id: 'q2', parts: [{ text: 'Text of q2' }] })
  live.edit('q2', words('Better'))
  await settled()
  expect(sent()).toMatchObject({ parent_id: 'a1', message: { parts: words('Better') } })
  expect(live.state.get().editing).toBeNull()
  await stream.send(snapshot(), finished())
  held.server.on('POST /runs', () => refusal(400, 'invalid', 'No.'))
  live.edit('q2', words('Again'))
  await vi.waitFor(() => expect(live.state.get().editing).toEqual({ id: 'q2', parts: words('Again') }))
  expect(live.state.get().problem).toBe('No.')
})

/** A chat with q1 ─ a1 ─ q2 ─ a2, as the server has it. */
async function loaded(more: Partial<Message> = {}, run_id: string | null = null): Promise<LiveChat> {
  const messages = [message('q1', null), message('a1', 'q1'), message('q2', 'a1'), message('a2', 'q2', more)]
  held.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'a2', settings: { options: { web: true }, model: { ...MODEL, model_id: 'big-1' }, effort: 'low' } }), messages, run_id })
  held.server.on('PATCH /chats/{chat_id}', ({ body }: Asked) => chat('c1', body))
  const live = new LiveChat('c1')
  live.attach()
  await settled()
  return live
}

test('a chat opens with its branch, its model and its options', async () => {
  const live = await loaded({ model: null }) // its model is not known any more
  expect(live.state.get()).toMatchObject({ phase: 'ready', leaf: 'a2', run: null })
  expect(live.composer.state.get()).toMatchObject({ models: [{ model: { model_id: 'big-1' }, effort: 'low' }], options: { web: true, memory: true } })
})

test('a chat goes on with the model of the reply it goes on from', async () => {
  const live = await loaded({ model: { connection_id: 'conn', connection: 'Test', id: 'fast-1', name: 'Fast 1', effort: 'high' } })
  expect(live.composer.state.get().models).toEqual([{ model: MODEL, effort: 'high' }])
})

test('loading again keeps finished messages as they are, so nothing is drawn again', async () => {
  const live = await loaded()
  const before = path(live)
  await live.load()
  expect(path(live).every((item, index) => item === before[index])).toBe(true)
})

test('a reply that is being written is followed when its chat is opened', async () => {
  const events = new Stream()
  held.server.on('GET /runs/{run_id}/events', events)
  const live = await loaded({ status: 'running', parts: [] }, 'run7')
  expect(live.state.get().run).toMatchObject({ id: 'run7', replies: ['a2'] })
  await events.send({ type: 'message', message: message('a2', 'q2') }, { type: 'end' })
  expect(live.state.get().run).toBeNull()
})

test('a chat that is not on the page lets go of its line, and has everything when it comes back', async () => {
  const live = new LiveChat('c1', NEW)
  const leave = live.attach()
  live.composer.settle([{ key: 'conn/fast-1', ref: MODEL, info: connection.models[0]!, connection }])
  live.send(words('Hi'))
  await settled()
  leave() // before the server said anything: it still has to get the message
  expect(stream.closed).toBe(false)
  await stream.send(snapshot())
  expect(stream.closed).toBe(true)
  expect(live.state.get().run).toBeNull()
  const messages = [message(sent().message.id, null, { role: 'user' }), (finished() as { message: Message }).message]
  held.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: messages[1]!.id }), messages, run_id: null })
  live.attach()
  await settled()
  expect(lastText(live)).toBe('Hello!')
})

test('a chat that does not exist is gone, one that cannot be loaded says why and can be tried again', async () => {
  held.server.on('GET /chats/{chat_id}', () => refusal(404, 'not_found', 'This chat does not exist.'))
  const live = new LiveChat('c1')
  live.attach()
  await settled()
  expect(live.state.get()).toMatchObject({ phase: 'gone' })
  held.server.on('GET /chats/{chat_id}', () => {
    throw new TypeError()
  })
  const other = new LiveChat('c2')
  await other.load()
  expect(other.state.get()).toMatchObject({ phase: 'failed', problem: 'Podium does not answer. Check that it is still running.' })
})

test('showing another version moves the branch and tells the server', async () => {
  const live = await loaded()
  live.show('a1')
  expect(held.server.to('PATCH /chats/{chat_id}')).toHaveLength(0) // it is shown already
  live.again('a1')
  await settled()
  await stream.send(snapshot(), finished())
  live.show('a1')
  expect(live.state.get().leaf).toBe('a2')
  await settled()
  expect(held.server.to('PATCH /chats/{chat_id}')[0]!.body).toEqual({ leaf_id: 'a2' })
})

test('a change is shown at once and taken back when it is refused', async () => {
  const live = await loaded()
  held.server.on('PATCH /chats/{chat_id}', () => refusal(500, 'internal', 'No.'))
  const done = live.change({ title: 'New name', pinned: true })
  expect(live.state.get().chat).toMatchObject({ title: 'New name', pinned_at: expect.any(String) })
  await done
  expect(live.state.get().chat).toMatchObject({ title: 'Chat c1', pinned_at: null })
})

test('before the first message a change is only kept for the start', async () => {
  const live = fresh()
  await live.change({ temporary: true })
  live.send(words('Secret'))
  await settled()
  expect(sent().chat).toEqual({ project_id: null, temporary: true })
})

test('allowing a tool goes to the run, and an answer that comes too late loads the chat', async () => {
  const live = fresh()
  live.send(words('Hi'))
  await settled()
  const tool = { type: 'tool', id: 't', name: 'run', status: 'approval' } as ToolPart
  await stream.send(snapshot(), { type: 'part', id: sent().replies[0].id, index: 0, part: tool })
  held.server.on('POST /runs/{run_id}/answer', null)
  await live.answer('m', 0, 'allow')
  expect(held.server.to('POST /runs/{run_id}/answer')[0]!.body).toEqual({ message_id: 'm', index: 0, decision: 'allow' })
  held.server.on('POST /runs/{run_id}/answer', () => refusal(404, 'not_found', 'Gone')).on('GET /chats/{chat_id}', { chat: chat('c1'), messages: [], run_id: null })
  await live.answer('m', 0, 'deny')
  expect(held.server.to('GET /chats/{chat_id}')).toHaveLength(1)
})

test('modules that are switched off are switched off for the model too', async () => {
  modules.set([{ id: 'memory', name: 'Memory', about: '', tools: ['remember'], whenOff: { memory: false }, fills: {} }])
  signInAs(someone({ default_model: MODEL, ui: { off: ['memory'] } }))
  const live = fresh()
  live.composer.set({ off: ['mcp:1'] })
  live.send(words('Hi'))
  await settled()
  expect(sent().options).toMatchObject({ memory: false, off: ['mcp:1', 'remember'] })
})

test('the list of chats has it on top at once, but never a temporary one', async () => {
  await dataOf('GET /chats')
  const live = fresh()
  live.send(words('Hello'))
  expect(knownData('GET /chats')!.chats.map(item => item.title)).toEqual(['Hello', 'Chat other'])
  forgetEverything()
  await dataOf('GET /chats')
  const secret = new LiveChat('c9', { project_id: null, temporary: true })
  secret.composer.choose([{ model: MODEL, effort: null }])
  secret.send(words('Psst'))
  expect(knownData('GET /chats')!.chats).toHaveLength(1)
})

/** The answer to a request comes when the test says so. */
function later(): { answer: Promise<unknown>; give(value: unknown): Promise<void> } {
  let resolve: (value: unknown) => void
  const answer = new Promise(done => (resolve = done))
  return { answer, give: value => (resolve(value), settled()) }
}
const OFFERS = [{ key: 'conn/fast-1', ref: MODEL, info: connection.models[0]!, connection }, { key: 'conn/big-1', ref: { ...MODEL, model_id: 'big-1' }, info: connection.models[1]!, connection }]
const withReply = (model: string) => ({
  chat: chat('c1', { leaf_id: 'a1' }),
  messages: [message('q1', null), message('a1', 'q1', { model: { connection_id: 'conn', connection: 'Test', id: model, name: '', effort: null } })],
  run_id: null,
})

test('a chat that is still loading does not take the usual model instead of its own', async () => {
  const slow = later()
  held.server.on('GET /chats/{chat_id}', () => slow.answer)
  const live = new LiveChat('c1')
  live.attach()
  live.composer.settle(OFFERS)
  await slow.give(withReply('big-1'))
  expect(live.composer.state.get().models).toEqual([{ model: { ...MODEL, model_id: 'big-1' }, effort: null }])
})

test('a message sent while its chat is still loading waits, and then follows the last reply', async () => {
  const slow = later()
  held.server.on('GET /chats/{chat_id}', () => slow.answer)
  const live = new LiveChat('c1')
  live.attach()
  live.composer.settle(OFFERS)
  live.composer.write('And then?')
  live.composer.send()
  await settled()
  expect(held.server.to('POST /runs')).toHaveLength(0)
  await slow.give(withReply('big-1'))
  expect(sent()).toMatchObject({ parent_id: 'a1', message: { parts: words('And then?') }, replies: [{ model: { model_id: 'big-1' } }] })
})

test('an answer from before a message was sent does not take that message away', async () => {
  const live = await loaded()
  const slow = later()
  held.server.on('GET /chats/{chat_id}', () => slow.answer)
  live.refresh()
  live.send(words('Quick'))
  await slow.give({ chat: chat('c1', { leaf_id: 'a2' }), messages: [message('q1', null)], run_id: null })
  await stream.send(snapshot())
  const { leaf, messages } = live.state.get()
  expect(leaf).toBe(sent().replies[0].id)
  expect(messages.has(sent().message.id)).toBe(true)
})

test('a chat opens with its own draft, not with the one of a new chat', async () => {
  localStorage.setItem('podium.draft.new', JSON.stringify({ text: 'For a new chat', pieces: [], at: 1 }))
  localStorage.setItem('podium.draft.c1', JSON.stringify({ text: 'For this chat', pieces: [], at: 1 }))
  expect(new LiveChat('c1').composer.text()).toBe('For this chat')
  expect(new LiveChat('c2').composer.text()).toBe('')
  expect(new LiveChat('c3', NEW).composer.text()).toBe('For a new chat')
})

test('what was chosen for a new chat is not undone when it is loaded later', async () => {
  const live = fresh()
  live.composer.set({ web: true })
  live.send(words('Hi'))
  await settled()
  await stream.send(snapshot(), finished(), { type: 'end' })
  live.composer.set({ web: false })
  held.server.on('GET /chats/{chat_id}', { ...withReply('fast-1'), chat: chat('c1', { leaf_id: 'a1', settings: { options: { web: true } } }) })
  await live.load()
  expect(live.composer.state.get().options.web).toBe(false)
})

test('two messages that are to go now both go, in their order, and are kept until then', async () => {
  held.server.on('POST /runs/{run_id}/stop', null)
  const live = fresh()
  live.send(words('One'))
  await settled()
  await stream.send(snapshot())
  live.send(words('Two'), 'now')
  live.send(words('Three'), 'now')
  expect(new LiveChat('c1').state.get().waiting.map(({ parts }) => parts)).toEqual([words('Two'), words('Three')])
  await stream.send(finished(0, { status: 'stopped' }))
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(2))
  expect(sent(1).message.parts).toEqual(words('Two'))
  await stream.send(snapshot(1), finished(1))
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(3))
  expect(sent(2).message.parts).toEqual(words('Three'))
})

test('a message sent right after Stop goes out as soon as the reply has stopped', async () => {
  held.server.on('POST /runs/{run_id}/stop', null)
  const live = fresh()
  live.send(words('One'))
  await settled()
  await stream.send(snapshot())
  live.stop()
  live.send(words('Something else'))
  await stream.send(finished(0, { status: 'stopped' }))
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(2))
  expect(held.server.to('POST /runs/{run_id}/stop')).toHaveLength(1)
})

function unreachable() {
  held.server.on('POST /runs', () => {
    throw new TypeError('Failed to fetch')
  })
}

test('a message that never reached Podium is there again when its chat is opened the next time', async () => {
  const live = await loaded()
  unreachable()
  live.send(words('My long question'))
  await vi.waitFor(() => expect(live.state.get().run!.lost).toBe(true))
  live.closing()
  live.stop()
  await settled()
  const next = await loaded()
  expect(next.state.get().waiting).toMatchObject([{ parts: words('My long question'), held: true }])
})

test('a message that did reach Podium while the window closed is not offered again', async () => {
  const live = await loaded()
  live.send(words('Sent'))
  live.closing()
  await settled()
  held.server.on('GET /chats/{chat_id}', { ...withReply('fast-1'), messages: [message('q1', null), message('a1', 'q1'), message(sent().message.id, 'a1', { role: 'user' })] })
  const next = new LiveChat('c1')
  await next.load()
  expect(next.state.get().waiting).toEqual([])
})

test('a first message that never reached Podium is in the box of the next new chat', async () => {
  unreachable()
  const live = fresh()
  live.send(words('My first question'))
  live.composer.write('And more')
  await vi.waitFor(() => expect(live.state.get().run!.lost).toBe(true))
  live.closing()
  held.server.on('GET /chats/{chat_id}', () => refusal(404, 'not_found', 'This chat does not exist.'))
  const undone = vi.fn()
  const reloaded = new LiveChat('c1', undefined, { undone })
  await reloaded.load()
  expect(undone).toHaveBeenCalled()
  expect(new LiveChat('c2', NEW).composer.text()).toBe('My first question\n\nAnd more')
  expect(new LiveChat('c3', NEW).composer.text()).toBe('My first question\n\nAnd more') // as a draft from now on
})

test('a first message that did reach Podium while the window closed is no draft', async () => {
  const live = fresh()
  live.send(words('Sent'))
  live.closing()
  held.server.on('GET /chats/{chat_id}', withReply('fast-1'))
  await new LiveChat('c1').load()
  expect(new LiveChat('c2', NEW).composer.text()).toBe('')
})

test('a first message that Podium has already stays in its chat', async () => {
  held.server.on('POST /runs', () => refusal(409, 'already_sent', 'Sent already.')).on('GET /chats/{chat_id}', withReply('fast-1'))
  const undone = vi.fn()
  const live = new LiveChat('c1', NEW, { undone })
  live.composer.settle(OFFERS)
  live.send(words('Hi'))
  await vi.waitFor(() => expect(live.state.get().run).toBeNull())
  await settled()
  expect(undone).not.toHaveBeenCalled()
  expect(lastText(live)).toBe('Text of a1')
})

test('a message that waited and went out from another window is not offered here as not sent', async () => {
  held.server.on('POST /runs/{run_id}/stop', null)
  const live = fresh()
  live.send(words('One'))
  await settled()
  await stream.send(snapshot())
  live.send(words('Two'))
  const other = new LiveChat('c1')
  expect(other.state.get().waiting).toHaveLength(1)
  await stream.send(finished())
  await vi.waitFor(() => expect(held.server.to('POST /runs')).toHaveLength(2))
  held.server.on('GET /chats/{chat_id}', { ...withReply('fast-1'), messages: [message(sent(1).message.id, null, { role: 'user' })] })
  await other.load()
  expect(other.state.get().waiting).toEqual([])
})

test('a message that was being changed when the window closed is open for changes the next time, once', async () => {
  const live = await loaded()
  live.startEditing('q2')
  live.state.set(now => ({ ...now, editing: { id: 'q2', parts: words('Half a cha') } }))
  live.closing()
  expect((await loaded()).state.get().editing).toEqual({ id: 'q2', parts: words('Half a cha') })
  expect((await loaded()).state.get().editing).toBeNull()
})

test('other windows hear of a question as soon as the server has it', async () => {
  const heard: unknown[] = []
  const other = new BroadcastChannel('podium')
  other.addEventListener('message', ({ data }) => heard.push(data))
  const live = await loaded()
  live.send(words('Hi'))
  await settled()
  await stream.send(snapshot())
  await vi.waitFor(() => expect(heard).toEqual([{ asked: 'c1' }]))
  other.close()
})

test('other windows hear of a new name, also of one that was chosen by hand', async () => {
  const heard: unknown[] = []
  const other = new BroadcastChannel('podium')
  other.addEventListener('message', ({ data }) => heard.push(data))
  const live = await loaded()
  await live.change({ title: 'By hand' })
  await vi.waitFor(() => expect(heard).toContainEqual({ chat: 'c1' }))
  live.send(words('Hi'))
  await settled()
  await stream.send(snapshot(), finished())
  await settled()
  heard.length = 0
  await stream.send({ type: 'title', chat_id: 'c1', title: 'A greeting' })
  await vi.waitFor(() => expect(heard).toContainEqual({ chat: 'c1' }))
  other.close()
})
