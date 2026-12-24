import { beforeEach, expect, test } from 'vitest'
import type { Connection } from '../api/types'
import { message, MODEL } from '../testing/chats'
import { signInAs, someone } from '../testing/people'
import { choiceOf, firstChoice, lastChoice, nameOf, offersOf } from './models'

const connection = (id: string, models: string[], more: Partial<Connection> = {}) =>
  ({ id, name: id, enabled: true, models: models.map(model => ({ id: model, name: '', kind: model.startsWith('embed') ? 'embedding' : 'chat' })), ...more }) as unknown as Connection
const offers = offersOf([connection('conn', ['fast-1', 'big-1', 'embed-1']), connection('off', ['x'], { enabled: false })])
const ref = (model_id: string) => ({ ...MODEL, model_id })

beforeEach(() => {
  signInAs()
  lastChoice.set(null)
})

test('only models one can chat with, of connections that are on, are offered', () => {
  expect(offers.map(offer => offer.key)).toEqual(['conn/fast-1', 'conn/big-1'])
  expect(offersOf([])).toEqual([])
})

test('for dictation there are models made for it, and those for chats that can listen', () => {
  const models = [{ id: 'whisper', kind: 'transcription' }, { id: 'gemma', kind: 'chat', transcribes: true }, { id: 'llama', kind: 'chat', transcribes: false }]
  const all = [connection('conn', [], { models } as Partial<Connection>)]
  expect(offersOf(all, 'transcription').map(offer => offer.info.id)).toEqual(['whisper', 'gemma'])
  expect(offersOf(all).map(offer => offer.info.id)).toEqual(['gemma', 'llama'])
})

test('a chat begins with its own model, then the default, then the last one, then any', () => {
  expect(firstChoice(offers)!.model).toEqual(ref('fast-1'))
  lastChoice.set({ model: ref('big-1'), effort: 'high' })
  expect(firstChoice(offers)).toEqual({ model: ref('big-1'), effort: 'high' })
  signInAs(someone({ default_model: ref('fast-1') }))
  expect(firstChoice(offers)).toEqual({ model: ref('fast-1'), effort: null })
  expect(firstChoice(offers, { model: ref('big-1'), effort: 'low' })).toEqual({ model: ref('big-1'), effort: 'low' })
  expect(firstChoice(offers, { model: ref('gone') })!.model).toEqual(ref('fast-1'))
  expect(firstChoice([])).toBeNull()
})

test('a reply can be tried again with its model as long as that is there', () => {
  const reply = message('a1', 'q1')
  expect(choiceOf(reply, offers)).toEqual({ model: MODEL, effort: null })
  expect(choiceOf({ ...reply, model: { ...reply.model!, connection_id: null } }, offers)).toBeNull()
  expect(choiceOf({ ...reply, model: { ...reply.model!, id: 'gone' } }, offers)).toBeNull()
})

test('a model without a name is called by its id', () => {
  expect(nameOf({ id: 'llama3', name: '' })).toBe('llama3')
  expect(nameOf({ id: 'x', name: 'Nice name' })).toBe('Nice name')
})
