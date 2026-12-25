import { expect, test } from 'vitest'
import { offersOf } from '../../chat/models'
import { connection, model } from '../../testing/window'
import { aboutConnection, headersIn, presetForKey } from './connections'
import { facts, groupsFor } from './groups'
import type { Preset } from '../../api/types'

const many = Array.from({ length: 400 }, (_, index) => model(`maker/model-${index}`))
const offers = offersOf([connection({ id: 'a', name: 'Many', models: many }), connection({ id: 'b', name: 'Many', models: [model('small')] })])
const factsOf = (more: Parameters<typeof model>[1], local = false) => facts(offersOf([connection({ local, models: [model('m', more)] })])[0]!)

test('of hundreds of models only the first are listed, and what is chosen', () => {
  const groups = groupsFor(offers, { chosen: ['a/maker/model-300'] })
  expect(groups.map(({ name, offers: shown, more }) => [name, shown.length, more])).toEqual([['Many', 13, 387], ['Many', 1, 0]])
  expect(groups[0]!.offers.at(-1)!.info.id).toBe('maker/model-300')
})

test('a connection that is called like the group of favourites keeps all its models', () => {
  const mine = offersOf([connection({ id: 'c', name: 'Favourites', models: [model('one'), model('two')] })])
  expect(groupsFor(mine, { favourites: ['c/one'] }).map(group => group.offers.length)).toEqual([1, 2])
})

test('a search looks at all of them, and finds nothing without a match', () => {
  expect(groupsFor(offers, { text: 'model-399' })[0]!.offers[0]!.info.id).toBe('maker/model-399')
  expect(groupsFor(offers, { text: 'qqq' })).toEqual([])
})

test('the facts are the price for providers and the size on this computer, and nothing that is not known', () => {
  expect(factsOf({ context: 200_000, price: { input: 3, output: 15 } })).toBe('200k · $3 / $15')
  expect(factsOf({ price: { input: 0, output: 0 } })).toBe('free')
  expect(factsOf({ loaded: true, price: { input: 3, output: 15 } }, true)).toBe('loaded')
  expect(factsOf({})).toBe('')
})

test('the longest known beginning of a key decides whose it is', () => {
  const presets = [{ id: 'one', key_prefixes: ['sk-'] }, { id: 'two', key_prefixes: ['sk-ant-'] }] as Preset[]
  expect(presetForKey(presets, '  sk-ant-1\n')?.id).toBe('two')
  expect(presetForKey(presets, 'hello')).toBeUndefined()
})

test('a connection says how many models it has, where it is, and which key it uses', () => {
  expect(aboutConnection(connection({ local: true, base_url: 'http://localhost:1234/v1', has_key: false }))).toBe('1 model · on this computer')
  expect(aboutConnection(connection({ key_env: 'OPENAI_API_KEY' }))).toBe('1 model · key from OPENAI_API_KEY')
})

test('headers are read line by line, and a line without a colon is none', () => {
  expect(headersIn('X-Team: blue\n\n Authorization: Basic a:b ')).toEqual({ 'X-Team': 'blue', Authorization: 'Basic a:b' })
  expect(headersIn('X-Team blue')).toBeNull()
})
