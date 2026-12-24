import { expect, test } from 'vitest'
import { beginning, sheetsOf } from './table'

const rows = (name: string, text: string) => sheetsOf(name, text).map(sheet => sheet.rows)

test('a line is a row, and what stands between the commas is a cell', () => {
  expect(sheetsOf('seeds.csv', 'name,row\nbeans,2\r\npeas,\n')).toEqual([{ name: '', rows: [['name', 'row'], ['beans', '2'], ['peas', '']] }])
})

test('a cell in quotes can hold commas, line breaks and quotes', () => {
  expect(rows('notes.csv', 'a,"one, two\nthree"\n"say ""hi""",b\n"",c')).toEqual([[['a', 'one, two\nthree'], ['say "hi"', 'b'], ['', 'c']]])
})

test.each([
  ['prices.csv', 'Artikel;Preis\nBohnen;2,50\n'],
  ['prices.tsv', 'Artikel\tPreis\nBohnen\t2,50\n'],
  ['prices.csv', '"Artikel, neu";Preis\nBohnen;2,50\n'],
])('the sign between the cells is the one the first line uses: %s %j', (name, text) => {
  expect(rows(name, text)[0]![1]).toEqual(['Bohnen', '2,50'])
})

test('a workbook has a table for every sheet, with the empty rows between two parts left out', () => {
  expect(sheetsOf('garden.xlsx', '# Seeds\nname\trow\nbeans\t2\n\npeas\t3\n\n# Water\nday\nMonday')).toEqual([
    { name: 'Seeds', rows: [['name', 'row'], ['beans', '2'], ['peas', '3']] },
    { name: 'Water', rows: [['day'], ['Monday']] },
  ])
})

test('of many cells only the first whole rows stay, over all sheets', () => {
  const sheets = sheetsOf('garden.xlsx', '# A\n1\t2\n3\t4\n\n# B\n5\t6\n7')
  expect(beginning(sheets, 7)).toEqual(sheets)
  expect(beginning(sheets, 5)).toEqual([sheets[0], { name: 'B', rows: [] }])
})

test('a quote that is never closed and lines of any length do no harm', () => {
  expect(rows('odd.csv', 'a,"b\nc,d')).toEqual([[['a', 'b\nc,d']]])
  expect(rows('odd.csv', 'a\nb,c,d\n"x"y,z')).toEqual([[['a'], ['b', 'c', 'd'], ['xy', 'z']]])
  expect(rows('odd.csv', '')).toEqual([[]])
  expect(rows('odd.csv', '"'.repeat(200_001))[0]).toHaveLength(1)
})
