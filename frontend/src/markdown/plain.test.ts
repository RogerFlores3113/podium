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
