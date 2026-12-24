import { expect, test } from 'vitest'
import { closeInline, heal } from './heal'
import { Parser } from './parser'

const DOC = `# Title

Some **bold** text with \`code\` and [a link](https://example.com).

- one
- two
  - inside

\`\`\`js
let a = 1

let b = 2
\`\`\`

| a | b |
|---|---|
| 1 | 2 |

> A quote

$$
x^2
$$

End.`

const shown = (text: string, done = false) => new Parser().read(text, done).map(block => block.token)

/** Reads the text as it arrives, letter by letter. */
function write(text: string, see: (parser: ReturnType<Parser['read']>, sofar: string) => void): Parser {
  const parser = new Parser()
  for (let end = 1; end <= text.length; end++) see(parser.read(text.slice(0, end), false), text.slice(0, end))
  return parser
}

test('a finished block is never read or drawn again', () => {
  const seen = new Map<number, unknown>()
  let changed = 0
  const parser = write(DOC, blocks => {
    for (const block of blocks.slice(0, -1)) {
      if (seen.has(block.key) && seen.get(block.key) !== block) changed++
      seen.set(block.key, block)
    }
  })
  expect(changed).toBe(0)
  const before = parser.read(DOC, false)
  const after = parser.read(DOC, true)
  expect(after.filter((block, index) => block === before[index]).length).toBeGreaterThanOrEqual(before.length - 1)
})

test('what stays at the end is what reading the whole text at once gives', () => {
  const kinds = (blocks: { type: string; raw: string }[]) => blocks.map(({ type, raw }) => [type, raw.trim()])
  const parser = write(DOC, () => {})
  expect(kinds(parser.read(DOC, true).map(block => block.token))).toEqual(kinds(shown(DOC, true)))
  expect(shown(DOC, true).map(token => token.type)).toEqual(['heading', 'paragraph', 'list', 'code', 'table', 'blockquote', 'math', 'paragraph'])
})

test('another text starts over', () => {
  const parser = new Parser()
  parser.read('# One\n\nText', false)
  expect(parser.read('Two', true).map(block => block.token.raw)).toEqual(['Two'])
})

test('a link that is explained further down works at the end', () => {
  const text = 'See [the docs][1].\n\nMore.\n\n[1]: https://example.com'
  const parser = write(text, () => {})
  const paragraph = parser.read(text, true)[0]!.token as unknown as { tokens: { type: string }[] }
  expect(paragraph.tokens.map(token => token.type)).toContain('link')
})

test('a stuck model cannot freeze or crash the reader', () => {
  for (const noise of ['> ', '**a** **', '*a ', '[', '| ', '$a', '`a']) {
    const started = performance.now()
    expect(shown(noise.repeat(30_000 / noise.length)).length).toBeGreaterThan(0)
    expect(performance.now() - started).toBeLessThan(1500) // seconds without the limits
  }
})

test('dollars are money unless they are maths', () => {
  const kinds = (text: string) => ((shown(text, true)[0] as unknown as { tokens: { type: string }[] }).tokens ?? []).map(token => token.type)
  expect(kinds('It costs $5 to $10.')).toEqual(['text'])
  expect(kinds('So $x+1$ and \\(y\\).')).toEqual(['text', 'inlineMath', 'text', 'inlineMath', 'text'])
  expect(shown('\\[ a \\]', true)[0]!.type).toBe('math')
})

test.each([
  ['a marker without text waits', 'Text\n\n- ', 'Text\n\n'],
  ['bold is closed while it is written', 'So **very imp', 'So **very imp**'],
  ['half a closing mark is not shown', 'So **bold*', 'So **bold**'],
  ['code is closed', 'Run `npm i', 'Run `npm i`'],
  ['half a link is its text', 'See [the docs](https://exa', 'See the docs'],
  ['half a picture is nothing', 'See ![a cat](https://exa', 'See '],
  ['half a tag and half an entity are nothing', 'Tom &am', 'Tom '],
  ['the language of a code block waits for the end of its line', '```py', '```\n'],
  ['half an end of a code block is not code', '```js\na\n``', '```js\na'],
  ['a table is a table from its first cell on', '| Name | Va', '| Name | Va\n| --- | --- |'],
  ['a snake_case word opens nothing', 'the my_var is', 'the my_var is'],
  ['two times two is not emphasis', '2 * 3 is', '2 * 3 is'],
  ['finished text stays as it is', 'All **done** here.', 'All **done** here.'],
])('%s', (_, written, healed) => expect(heal(written)).toBe(healed))

test('marks without end are noise and are left alone', () => {
  const noise = '**a '.repeat(9)
  expect(closeInline(`${noise}b`)).toBe(`${noise}b`)
})
