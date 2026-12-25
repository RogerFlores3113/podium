import { expect, test } from 'vitest'
import { distance } from './find'

const ordered = (wanted: string, ...texts: string[]) => texts.toSorted((a, b) => distance(a, wanted)! - distance(b, wanted)!)

test('letters that were left out do not matter, and neither do capitals and spaces', () => {
  expect(distance('Claude Sonnet 5', 'snt5')).not.toBeNull()
  expect(distance('gpt-5 mini', 'GPT mini')).not.toBeNull()
})

test('a letter that is missing, or in another order, is no match', () => {
  expect(distance('Sonnet', 'sonnets')).toBeNull()
  expect(distance('Sonnet', 'tennos')).toBeNull()
  expect(distance('Sonnet', 'oo')).toBeNull()
  expect(distance('', 'a')).toBeNull()
})

test('what stands together comes before what is spread out, and what comes early before what comes late', () => {
  expect(ordered('mini', 'm1 in the inn i', 'gemini', 'mini')).toEqual(['mini', 'gemini', 'm1 in the inn i'])
})

test('nothing wanted fits everything equally well', () => {
  expect([distance('Sonnet', ''), distance('', ' ')]).toEqual([0, 0])
})
