import { fireEvent } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { signInAs, someone } from '../testing/people'
import { command, keysFor, run, startShortcuts } from './commands'
import type { Command } from './module'
import { modules, register } from './registry'
import { me } from './me'

const opened = vi.fn()
const search: Command = { id: 'search', name: 'Search', keys: 'mod+k', run: opened }
let stop = () => {}

beforeEach(() => {
  opened.mockReset()
  signInAs()
  stop = startShortcuts()
})
afterEach(() => {
  stop()
  modules.set([])
  me.set(null)
})
const add = (...commands: Command[]) => register({ id: 'm', name: '', about: '', fills: { command: commands } })
const press = () => fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true })

test('a shortcut runs its command and the browser does not see the key', () => {
  add(search)
  expect(press()).toBe(false)
  expect(opened).toHaveBeenCalledOnce()
})

test('a command that cannot be used now leaves the key to the browser', () => {
  add({ ...search, when: () => false })
  expect(press()).toBe(true)
  expect(opened).not.toHaveBeenCalled()
})

test('people can choose other keys, or none', () => {
  add(search)
  signInAs(someone({ ui: { keys: { search: 'mod+shift+f' } } }))
  expect(keysFor(search)).toEqual(['mod+shift+f'])
  press()
  expect(opened).not.toHaveBeenCalled()
  signInAs(someone({ ui: { keys: { search: '' } } }))
  expect(keysFor(search)).toEqual([])
})

test('a key that was used already, or belongs to an open dialog, does nothing more', () => {
  add(search)
  const used = (event: Event) => event.preventDefault()
  document.body.addEventListener('keydown', used)
  press()
  document.body.removeEventListener('keydown', used)
  document.body.innerHTML = '<dialog open></dialog>'
  press()
  document.body.innerHTML = ''
  expect(opened).not.toHaveBeenCalled()
})

test('a command can be run by its id, and one that does not exist is ignored', () => {
  add(search)
  run('search')
  run('nothing')
  expect(opened).toHaveBeenCalledOnce()
  expect(command('nothing')).toBeUndefined()
  expect(keysFor({ id: 'x', name: 'X', run() {} })).toEqual([])
})

test('a key that is held down runs its command once, and the browser still does not see it', () => {
  add(search)
  press()
  expect(fireEvent.keyDown(document.body, { key: 'k', ctrlKey: true, repeat: true })).toBe(false)
  expect(opened).toHaveBeenCalledOnce()
})
