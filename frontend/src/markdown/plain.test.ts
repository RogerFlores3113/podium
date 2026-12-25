import { expect, test } from 'vitest'
import { plainBlocks } from './plain'

test('only the words are left', () => {
  expect(plainBlocks('## When to **sow**\n\nIn *May*, see [the plan](https://a.example "x") &amp; `beds.md`.\nNot  before.')).toEqual([
    'When to sow',
    'In May, see the plan & beds.md. Not before.',
  ])
})

test('lists, quotes and tables are read line by line', () => {
  expect(plainBlocks('- Peas\n- Beans\n  1. Runner\n\n> Dig first\n\n| Month | What |\n|---|---|\n| May | **Beans** |')).toEqual(['Peas', 'Beans', 'Runner', 'Dig first', 'Month, What', 'May, Beans'])
})

test('code, maths and lines are left out', () => {
  expect(plainBlocks('```js\nlet a\n```\n\n$$x^2$$\n\n---\n\nIt is $x$ then.')).toEqual(['It is then.'])
  expect(plainBlocks('')).toEqual([])
})

test('noise from a stuck model neither fails nor holds up the page', () => {
  expect(plainBlocks('> '.repeat(15_000) + 'x').length).toBe(1)
  const started = performance.now()
  plainBlocks('**a** **'.repeat(3750))
  expect(performance.now() - started).toBeLessThan(1500) // more than three seconds without the limits
})

test('boxes of tasks are not read, and a break in a table is a space', () => {
  expect(plainBlocks('- [x] sow\n\n- [ ] water\n\n| a<br>b |\n|---|')).toEqual(['sow', 'water', 'a b'])
})
