import { expect, test } from 'vitest'
import { keysOf, matches, shown } from './keys'

// jsdom has no Mac, so "mod" is Ctrl here. The browser tests cover the Mac.
const press = (key: string, more: KeyboardEventInit = {}) => new KeyboardEvent('keydown', { key, ...more })

test('a shortcut needs exactly its own modifier keys', () => {
  expect(matches('mod+shift+o', press('O', { ctrlKey: true, shiftKey: true }))).toBe(true)
  expect(matches('mod+shift+o', press('o', { ctrlKey: true }))).toBe(false)
  expect(matches('mod+k', press('k', { ctrlKey: true, altKey: true }))).toBe(false)
  expect(matches('escape', press('Escape'))).toBe(true)
})

test('ctrl means the same as mod where there is no Command key', () => {
  expect(matches('ctrl+shift+m', press('M', { ctrlKey: true, shiftKey: true }))).toBe(true)
})

test('a sign that needs Shift on some keyboards still matches', () => {
  expect(matches('mod+/', press('/', { ctrlKey: true, shiftKey: true, code: 'Digit7' }))).toBe(true)
  expect(matches('mod+shift+/', press('/', { ctrlKey: true }))).toBe(false)
})

test('keyboards without Latin letters go by the place of the key', () => {
  expect(matches('mod+k', press('л', { ctrlKey: true, code: 'KeyK' }))).toBe(true)
  expect(matches('alt+o', press('ø', { altKey: true, code: 'KeyO' }))).toBe(true)
})

test('keys pressed while choosing a word are not shortcuts', () => {
  expect(matches('enter', press('Enter', { isComposing: true }))).toBe(false)
})

test('what is pressed can be recorded, but not a modifier alone', () => {
  expect(keysOf(press('O', { ctrlKey: true, shiftKey: true }))).toBe('mod+shift+o')
  expect(keysOf(press('Shift', { shiftKey: true }))).toBeNull()
  expect(keysOf(press(' ', { ctrlKey: true }))).toBe('mod+space')
})

test('shortcuts are shown the way the system writes them', () => {
  expect(shown('mod+shift+o')).toBe('Ctrl+Shift+O')
  expect(shown('escape')).toBe('Esc')
  expect(shown('mod+/')).toBe('Ctrl+/')
  expect(shown('mod++')).toBe('Ctrl++')
})
