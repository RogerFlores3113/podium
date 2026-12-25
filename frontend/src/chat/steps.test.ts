import { afterEach, expect, test } from 'vitest'
import type { Part, ReasoningPart, ToolPart } from '../api/types'
import { modules, register } from '../core/registry'
import { signInAs } from '../testing/people'
import { groupsOf, hasMore, lineOf, summary, told } from './steps'

const text = (value: string): Part => ({ type: 'text', text: value, step: 0 })
const thought = (ms: number | null, value = 'Hm.') => ({ type: 'reasoning', text: value, ms, step: 0 }) as ReasoningPart
const tool = (more: Partial<ToolPart> = {}) =>
  ({ type: 'tool', id: 't', name: 'water', title: 'Water plants', server: { id: 's', name: 'Garden' }, input: {}, status: 'done', ms: 1000, step: 0, ...more }) as ToolPart
afterEach(() => modules.set([]))

test('steps that follow each other are one group, and text between them parts them', () => {
  const parts = [thought(1), tool(), text('So.'), tool(), text('Done.')]
  expect(groupsOf(parts)).toEqual([{ at: 0, steps: [parts[0], parts[1]] }, { at: 2, part: parts[2] }, { at: 3, steps: [parts[3]] }, { at: 4, part: parts[4] }])
  expect(groupsOf([])).toEqual([])
})

test('a tool says how it ended, and a module can say it in better words', () => {
  signInAs()
  expect(lineOf(tool())).toEqual({ title: 'Water plants', note: 'Garden' })
  expect(lineOf(tool({ status: 'denied', server: null }))).toEqual({ title: 'Water plants', note: 'you declined' })
  register({ id: 'm', name: '', about: '', fills: { toolView: [{ tools: ['water'], line: part => told(part, 'Watering', 'Watered', 'bed 2') }] } })
  expect(lineOf(tool())).toEqual({ title: 'Watered', note: 'bed 2' })
  expect(lineOf(tool({ status: 'error' }))).toEqual({ title: 'Watering', note: 'bed 2 · did not work' })
})

test('one line stands for all steps: the last one while they go on, the time when they are over', () => {
  expect(summary([thought(4000), tool()], true).title).toBe('Water plants')
  expect(summary([tool({ status: 'approval' })], true)).toEqual({ title: 'Waiting for you', note: 'Water plants' })
  expect(summary([thought(4000), tool()], false)).toEqual({ title: 'Worked for 5 seconds', note: '1 step' })
  expect(summary([thought(1000), thought(2000)], false)).toEqual({ title: 'Thought for 3 seconds' })
  expect(summary([tool({ ms: null }), tool({ ms: null })], false)).toEqual({ title: 'Worked on it', note: '2 steps' })
})

test('thoughts without words have nothing to open', () => {
  expect(hasMore([thought(1, ' ')])).toBe(false)
  expect(hasMore([thought(1, ' '), tool()])).toBe(true)
})
