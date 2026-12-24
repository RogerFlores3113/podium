import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { signInAs, someone } from '../testing/people'
import type { Module } from './module'
import { isOn, modules, register, slot, takenAway, useSlot } from './registry'
import { me } from './settings'

afterEach(() => {
  modules.set([])
  me.set(null)
})

const row = (id: string, order?: number) => ({ id, order, name: id, to: `/${id}` })
const module = (id: string, more: Partial<Module> = {}): Module => ({ id, name: id, about: '', fills: { sidebarRow: [row(id)] }, ...more })
const rows = () => slot('sidebarRow').map(item => item.id)

test('modules fill places in order, first come first where the order is the same', () => {
  signInAs()
  register(module('files'), module('prompts'), module('search', { fills: { sidebarRow: [row('search', 10)] } }))
  expect(rows()).toEqual(['search', 'files', 'prompts'])
  expect(slot('theme')).toEqual([])
})

test('switching a module off takes everything of it away, and switching it on brings it back', () => {
  signInAs()
  const stop = vi.fn()
  const start = vi.fn(() => stop)
  register(module('files', { start, tools: ['read_file'], whenOff: { web: false } }), module('prompts'))
  const { result } = renderHook(() => useSlot('sidebarRow'))
  expect(start).toHaveBeenCalledOnce()
  act(() => signInAs(someone({ ui: { off: ['files'] } })))
  expect(result.current.map(item => item.id)).toEqual(['prompts'])
  expect(stop).toHaveBeenCalledOnce()
  expect(takenAway()).toEqual({ off: ['read_file'], web: false })
  act(() => signInAs())
  expect(rows()).toEqual(['files', 'prompts'])
  expect(start).toHaveBeenCalledTimes(2)
  expect(takenAway()).toEqual({ off: [] })
})

test('a part Podium cannot do without ignores the switch', () => {
  signInAs(someone({ ui: { off: ['chat'] } }))
  expect(isOn(module('chat', { fixed: true }))).toBe(true)
  expect(isOn(module('chat'))).toBe(false)
})

test('a module that cannot work here is not offered', () => {
  signInAs(someone({}, { abilities: { connections: true, mcp_programs: false, modules: false } }))
  expect(isOn(module('programs', { works: person => person.abilities.mcp_programs }))).toBe(false)
})

test('an id that is taken stays with the first', () => {
  signInAs()
  register(module('files'))
  register(module('files', { name: 'Other' }))
  expect(modules.get().map(item => item.name)).toEqual(['files'])
})

test('nothing is shown to someone who is not signed in', () => {
  register(module('files'))
  expect(rows()).toEqual([])
})

test('a change that does not touch the modules draws nothing again', () => {
  signInAs()
  register(module('files'))
  const before = slot('sidebarRow')
  signInAs(someone({ about: 'me' }))
  expect(slot('sidebarRow')).toBe(before)
})
