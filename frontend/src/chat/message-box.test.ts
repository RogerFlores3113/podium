import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { dataOf, forgetEverything } from '../api/data'
import type { FilePart, ModelInfo } from '../api/types'
import type { OpenChat, Piece } from '../core/module'
import { createStore, recall } from '../core/store'
import { toasts } from '../core/toasts'
import { chat, MODEL } from '../testing/chats'
import { signInAs } from '../testing/people'
import { refusal, settled, withServer } from '../testing/server'
import { connection } from '../testing/window'
import { MessageBox, pieceOf } from './message-box'
import { lastChoice, type Offer } from './models'

const held = withServer()
const send = vi.fn()
const offer = (id: string): Offer => {
  const ref = { ...MODEL, model_id: id }
  return { key: `conn/${id}`, ref, info: { id, name: '' } as ModelInfo, connection: { id: 'conn' } as Offer['connection'] }
}
const FILE: FilePart = { type: 'file', file_id: 'f1', name: 'a.pdf', mime: 'application/pdf', kind: 'pdf', size: 2000 }

beforeEach(() => {
  forgetEverything()
  signInAs()
  lastChoice.set(null)
  toasts.set([])
  send.mockReset()
})
afterEach(() => void vi.useRealTimers())

function box(settings?: Record<string, unknown>): MessageBox {
  const known = settings && chat('c1', { settings })
  return boxOf({ chat: known ?? null, phase: known ? 'ready' : 'new' })
}
function boxOf(state: object): MessageBox {
  const start = { project_id: null, temporary: false }
  return new MessageBox({ id: 'c1', state: createStore({ start, ...state }), send } as unknown as OpenChat)
}
function mounted(settings?: Record<string, unknown>) {
  const made = box(settings)
  const field = document.createElement('textarea')
  document.body.append(field)
  return { made, field, leave: made.mount(field) }
}
function type(made: MessageBox, field: HTMLTextAreaElement, text: string) {
  field.value = text
  made.typed()
}

test('what was typed is there again in the next new chat', () => {
  vi.useFakeTimers()
  const { made, field } = mounted()
  type(made, field, 'Half a thought')
  vi.advanceTimersByTime(250)
  expect(box().text()).toBe('Half a thought')
  expect(box({}).text()).toBe('') // a chat has its own draft
})

test('a new chat in a project has a draft of its own', () => {
  vi.useFakeTimers()
  const inProject = () => boxOf({ chat: null, phase: 'new', start: { project_id: 'p1', temporary: false } })
  const { made, field } = mounted()
  type(made, field, 'For anywhere')
  const garden = inProject()
  garden.write('For the garden')
  vi.advanceTimersByTime(250)
  expect([box().text(), inProject().text()]).toEqual(['For anywhere', 'For the garden'])
})

test('what is written for the person does not go into another field that has the focus', () => {
  const { made, field } = mounted()
  const other = document.body.appendChild(document.createElement('input'))
  document.execCommand = () => {
    other.value = 'wrong'
    return true
  }
  vi.spyOn(field, 'focus').mockImplementation(() => {}) // an open dialog keeps the focus
  other.focus()
  made.write('Hello')
  Reflect.deleteProperty(document, 'execCommand')
  other.remove()
  expect([made.text(), field.value, other.value]).toEqual(['Hello', 'Hello', ''])
})

test('leaving the page keeps the last letters too', () => {
  const { made, field, leave } = mounted()
  type(made, field, 'Hey')
  leave()
  expect(box().text()).toBe('Hey')
  expect(made.text()).toBe('Hey')
})

test('sending gives text and pieces, empties the box and forgets the draft', () => {
  const { made, field } = mounted()
  made.settle([offer('fast-1')])
  made.add(pieceOf(FILE))
  type(made, field, '  What is this? \n')
  expect(made.state.get().blank).toBe(false)
  made.send()
  expect(send).toHaveBeenCalledExactlyOnceWith([FILE, { type: 'text', text: 'What is this?', step: 0 }], 'wait')
  expect([field.value, made.state.get().blank, made.state.get().pieces]).toEqual(['', true, []])
  expect(recall('draft.new')).toBeUndefined()
})

test('what is sent before Podium has said which models there are goes once it has', async () => {
  held.server.on('GET /connections', [connection()])
  const { made, field } = mounted()
  type(made, field, 'Hi')
  made.send()
  made.send() // somebody presses the key again
  expect([send.mock.calls.length, field.value]).toEqual([0, 'Hi'])
  await vi.waitFor(() => expect(send).toHaveBeenCalledWith([{ type: 'text', text: 'Hi', step: 0 }], 'wait'))
  await settled()
  expect([send.mock.calls.length, field.value, toasts.get()]).toEqual([1, '', []])
})

test('when Podium cannot say which models there are, the message stays and the reason is told', async () => {
  held.server.on('GET /connections', () => refusal(500, 'internal', 'The disk is full.'))
  const { made, field } = mounted()
  type(made, field, 'Hi')
  made.send()
  await vi.waitFor(() => expect(toasts.get().at(-1)?.text).toBe('The disk is full.'))
  expect([send.mock.calls.length, field.value]).toEqual([0, 'Hi'])
})

test('nothing is sent while there is nothing to send, no model, or a file on its way', async () => {
  held.server.on('GET /connections', [])
  await dataOf('GET /connections')
  const { made, field } = mounted()
  made.send()
  type(made, field, 'Hi')
  made.send()
  expect(toasts.get().at(-1)!.text).toBe('Choose a model first.')
  made.settle([offer('fast-1')])
  made.add({ id: 'u', name: 'big.zip', part: null, progress: 0.4 })
  made.send()
  expect(toasts.get().at(-1)!.text).toContain('Still on its way')
  made.update('u', { problem: 'Too big.' })
  made.send()
  expect(toasts.get().at(-1)!.text).toContain('could not be added')
  expect(send).not.toHaveBeenCalled()
  expect(field.value).toBe('Hi')
  made.remove('u')
  made.send()
  expect(send).toHaveBeenCalledOnce()
})

test('a draft keeps what is ready, not what was still on its way', () => {
  const made = box()
  made.add({ id: 'u', name: 'big.zip', part: null })
  made.add(pieceOf(FILE))
  expect(box().state.get().pieces.map((piece: Piece) => piece.name)).toEqual(['a.pdf'])
})

test('what stands around the cursor can be asked for, also when the chat is not on the page', () => {
  const made = box()
  made.write('Buy some beans')
  expect(made.around()).toEqual(['Buy some beans', ''])
  const field = document.createElement('textarea')
  document.body.append(field)
  const leave = made.mount(field)
  field.setSelectionRange(4, 8)
  expect(made.around()).toEqual(['Buy ', ' beans'])
  leave()
  field.remove()
  expect(made.around()).toEqual(['Buy some beans', ''])
})

test('text is put where the cursor is, or in place of everything', () => {
  const { made, field } = mounted()
  type(made, field, 'Hello world')
  field.setSelectionRange(5, 5)
  made.write(' big')
  expect(field.value).toBe('Hello big world')
  made.write('Other', 'all')
  expect(field.value).toBe('Other')
  expect(box().text()).toBe('') // saved a moment later
})

test('text takes the place of a piece, and the cursor and the focus stay where the person is', () => {
  const { made, field } = mounted()
  type(made, field, 'Buy milk')
  field.setSelectionRange(7, 7)
  const before = document.activeElement
  made.write('beans, ', [4, 4])
  expect([field.value, field.selectionStart, document.activeElement]).toEqual(['Buy beans, milk', 14, before])
  made.write('Get', [0, 3])
  expect([field.value, field.selectionStart]).toEqual(['Get beans, milk', 14])
  field.setSelectionRange(4, 9)
  made.write('peas', [4, 9])
  expect([field.value, field.selectionStart, field.selectionEnd]).toEqual(['Get peas, milk', 8, 8])
})

test('a piece can be replaced while the chat is not on the page', () => {
  const made = box()
  made.write('Buy milk')
  made.write('beans, ', [4, 4])
  expect(made.text()).toBe('Buy beans, milk')
})

test('text can be put in before the field is there', () => {
  const made = box()
  made.write('From a prompt')
  const field = document.createElement('textarea')
  made.mount(field)
  expect(field.value).toBe('From a prompt')
  expect(made.state.get().blank).toBe(false)
})

test('a message that could not be sent comes back, unless something else was typed', () => {
  const made = box()
  expect(made.restore([FILE, { type: 'text', text: 'Hi', step: 0 }])).toBe(true)
  expect([made.text(), made.state.get().pieces[0]!.part]).toEqual(['Hi', FILE])
  expect(made.restore([{ type: 'text', text: 'Other', step: 0 }])).toBe(false)
  expect(made.text()).toBe('Hi')
})

test('a chat takes over its model and options once, and choices made since stay', () => {
  const made = box({ model: { ...MODEL, model_id: 'big-1' }, effort: 'high', options: { web: true } })
  made.settle([offer('fast-1'), offer('big-1')])
  expect(made.state.get()).toMatchObject({ models: [{ model: { model_id: 'big-1' }, effort: 'high' }], options: { web: true, memory: true } })
  made.choose([{ model: { ...MODEL, model_id: 'fast-1' }, effort: null }])
  made.set({ web: false })
  made.settle([offer('fast-1'), offer('big-1')])
  expect(made.state.get()).toMatchObject({ models: [{ model: { model_id: 'fast-1' } }], options: { web: false } })
  expect(lastChoice.get()!.model.model_id).toBe('fast-1')
})

test('a model that is not there any more makes room for one that is', () => {
  const made = box({ model: MODEL })
  made.settle([offer('fast-1')])
  made.settle([offer('big-1')])
  expect(made.state.get().models.map(choice => choice.model.model_id)).toEqual(['big-1'])
  made.settle([]) // the list could not be loaded: nothing is known to be gone
  expect(made.state.get().models).toHaveLength(1)
})

test('web search in a new chat is remembered for the next one, in an old chat it is not', () => {
  box().set({ web: true })
  expect(box().state.get().options.web).toBe(true)
  box({}).set({ web: false })
  expect(box().state.get().options.web).toBe(true)
})

test('pieces are named after what they are', () => {
  expect(pieceOf(FILE)).toMatchObject({ id: 'f1', name: 'a.pdf', note: '2 KB', panel: { id: 'file', value: 'f1' } })
  expect(pieceOf({ ...FILE, kind: 'image' }).picture).toBe('/api/files/f1/content?key=key')
  expect(pieceOf({ type: 'skill', name: 'review' })).toMatchObject({ name: '/review', note: 'Skill' })
  expect(pieceOf({ type: 'quote', text: 'So be it', message_id: null })).toMatchObject({ name: 'So be it', note: 'Quote' })
  expect(pieceOf({ type: 'quote', text: 'Sow\n\n  now. '.repeat(500), message_id: null }).name).toBe('Sow now. Sow now. Sow now. Sow now. Sow now. Sow now. Sow no…')
})

test('a window where nothing was typed leaves the draft of another window alone', () => {
  const blank = mounted()
  const { made, field, leave } = mounted()
  type(made, field, 'Typed over there')
  leave()
  blank.leave()
  expect(box().text()).toBe('Typed over there')
})
