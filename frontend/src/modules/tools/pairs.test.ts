import { expect, test } from 'vitest'
import { changesIn, linesFor, SAVED } from './pairs'
import { aboutServer, commandLine } from './servers'
import { server, tool } from './testing'

test('saved values stand there as dots, and lines that stay as they are change nothing', () => {
  const names = ['GITHUB_TOKEN', 'DEBUG']
  expect(linesFor(names, '=')).toBe(`GITHUB_TOKEN=${SAVED}\nDEBUG=${SAVED}`)
  expect(changesIn(linesFor(names, '='), '=', names)).toEqual({})
  expect(changesIn(linesFor(['X-Team'], ':'), ':', ['X-Team'])).toEqual({})
})

test('a new value replaces the old one, and a line that is gone takes its value away', () => {
  expect(changesIn('B = two=2\n\nC=3', '=', ['A', 'B'])).toEqual({ A: null, B: 'two=2', C: '3' })
})

test('a line that is not a pair is not guessed at', () => {
  expect(changesIn('just words', '=', [])).toBeNull()
  expect(changesIn('A=', '=', [])).toBeNull()
  expect(changesIn('=1', '=', [])).toBeNull()
})

test('a command shows where every argument begins and ends', () => {
  expect(commandLine('npx', ['-y', '@scope/server@1.2', '/home/me'])).toBe('npx -y @scope/server@1.2 /home/me')
  expect(commandLine('run', ['my notes', 'a"b', 'C:\\x', '', '&&'])).toBe('run "my notes" "a\\"b" "C:\\\\x" "" "&&"')
})

test('a server says how many of its tools can be used, or what is wrong', () => {
  const tools = [tool('a'), tool('b', { rule: 'ask', changed: true }), tool('c', { rule: 'off' })]
  expect(aboutServer(server({ tools }))).toBe('2 tools · 1 changed since you allowed them')
  expect(aboutServer(server({ state: 'failed', message: 'npx was not found.' }))).toBe('npx was not found.')
  expect(aboutServer(server({ state: 'off', tools }))).toBe('Off')
})
