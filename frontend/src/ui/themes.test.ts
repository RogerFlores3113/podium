// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs'
import { expect, test } from 'vitest'

const css = readFileSync('src/ui/themes.css', 'utf8')
const themes = [...css.matchAll(/data-theme='([\w-]+)'\] \{([^}]+)\}/g)].map(([, name, body]) => ({
  name: name!,
  tokens: Object.fromEntries([...body!.matchAll(/--([\w-]+): ([^;]+);/g)].map(([, token, value]) => [token!, value!])),
}))

const channel = (part: number) => (part <= 0.03928 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4)
function light(hex: string): number {
  const [red, green, blue] = [1, 3, 5].map(at => channel(parseInt(hex.slice(at, at + 2), 16) / 255)) as [number, number, number]
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue
}
function contrast(a: string, b: string): number {
  const [low, high] = [light(a), light(b)].toSorted((x, y) => x - y) as [number, number]
  return (high + 0.05) / (low + 0.05)
}

const GROUNDS = ['bg', 'side', 'surface', 'surface-2']
const PAIRS: [text: string, ground: string, least: number][] = [
  ...GROUNDS.map(ground => ['text', ground, 7] as [string, string, number]),
  ...['muted', 'accent', 'bad'].flatMap(text => GROUNDS.map(ground => [text, ground, 4.5] as [string, string, number])),
  ...['ok', 'warn', 'bad'].map(text => [text, `${text}-bg`, 4.5] as [string, string, number]),
  ...['key', 'text', 'number', 'name', 'comment'].map(kind => [`code-${kind}`, 'surface', 4.5] as [string, string, number]),
  ['accent-text', 'accent', 4.5],
  ['fill-text', 'fill', 4.5],
  ['text', 'mark', 7],
]

test('there is a theme for light and for dark, with names that differ', () => {
  expect(themes.length).toBeGreaterThanOrEqual(2)
  expect(new Set(themes.map(theme => theme.name)).size).toBe(themes.length)
})

test.each(themes)('$name names the same tokens as the first theme', ({ tokens }) => {
  expect(Object.keys(tokens)).toEqual(Object.keys(themes[0]!.tokens))
})

test.each(themes)('everything can be read in $name', ({ tokens }) => {
  const weak = PAIRS.map(([text, ground, least]) => ({ text, ground, least, is: contrast(tokens[text]!, tokens[ground]!) })).filter(
    pair => pair.is < pair.least,
  )
  expect(weak.map(pair => `${pair.text} on ${pair.ground} is ${pair.is.toFixed(2)}, not ${pair.least}`)).toEqual([])
})

test('no other stylesheet has a colour of its own', () => {
  const files = readdirSync('src', { recursive: true, encoding: 'utf8' }).filter(file => file.endsWith('.css') && !file.endsWith('themes.css'))
  const found = files.flatMap(file => {
    const lines = readFileSync(`src/${file}`, 'utf8').split('\n')
    return lines.filter(line => /#[0-9a-f]{3,8}\b|\b(rgba?|hsla?|oklch)\((?!var)/i.test(line)).map(line => `${file}: ${line.trim()}`)
  })
  expect(found).toEqual([])
})
