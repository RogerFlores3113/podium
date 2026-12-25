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
  ['half maths inside a line waits', 'So $$x + ', 'So '],
  ['a mark of maths that never ends does not hide the rest', `The pid is $$ ${'and more '.repeat(30)}`, `The pid is $$ ${'and more '.repeat(30)}`],
  ['neither does the other one', `A group \\( ${'and more '.repeat(30)}`, `A group \\( ${'and more '.repeat(30)}`],
  ['a name with a dollar is not maths', 'Set $HOME to', 'Set $HOME to'],
  ['a smaller sign with words after it hides nothing', 'If a <b then more', 'If a <b then more'],
  ['the end of code inside of code is not yet the end', '````md\n```js\na\n```', '````md\n```js\na'],
  ['finished text stays as it is', 'All **done** here.', 'All **done** here.'],
])('%s', (_, written, healed) => expect(heal(written)).toBe(healed))

test('marks without end are noise and are left alone', () => {
  const noise = '**a '.repeat(9)
  expect(closeInline(`${noise}b`)).toBe(`${noise}b`)
})

test('lines that end as Windows ends them are read once', () => {
  const list = Array.from({ length: 12 }, (_, at) => `- item ${at}`).join('\r\n')
  const text = `${list}\r\n\r\nAfter.\r\n\r\nLast.`
  const parser = new Parser()
  parser.read(text, false)
  expect(parser.read(`${text}.`, false).map(block => block.token.raw.trim())).toEqual([list.replaceAll('\r\n', '\n'), 'After.', 'Last..'])
})

const inside = (text: string) => (shown(text, true)[0] as unknown as { tokens: { type: string; text: string }[] }).tokens

test.each([
  ['中文**重点：**后面', '重点：'],
  ['中文**（注）**后面', '（注）'],
  ['그는 **"네"**라고 했다', '"네"'],
])('bold text next to letters without spaces between words: %s', (text, bold) => {
  expect(inside(text).find(token => token.type === 'strong')?.text).toBe(bold)
})

test('stars around numbers stay', () => {
  expect(inside('2**(3)**4 and a ** b **').filter(token => token.type !== 'text')).toEqual([])
})

test('a dollar behind a number is money', () => {
  expect(inside('It costs 5$, 10$ or 5$/10$.').every(token => token.type === 'text')).toBe(true)
})

test.each(['Copy it to $HOME/$USER now.', 'It is $PATH:$HOME/bin.', 'Use ${HOME}/${USER}.'])(
  'names of a shell are no formulas: %s',
  text => {
    expect(inside(text).every(token => token.type === 'text')).toBe(true)
  },
)

test('a formula can have an ending', () => {
  const formulas = inside('The $n$th row, the $k$-th one and $x$为.').filter(token => token.type === 'inlineMath')
  expect(formulas.map(token => token.text)).toEqual(['n', 'k', 'x'])
  expect(inside('_where $x$ is $y$_')[0]).toMatchObject({ type: 'em', tokens: [{}, { text: 'x' }, {}, { text: 'y' }] })
})

test('a very long paragraph keeps its formatting', () => {
  const tokens = inside('Some **bold** words and `code` here. '.repeat(400))
  expect(tokens.filter(token => token.type === 'strong')).toHaveLength(400)
})

test('a line that only looks like the address of a link is not lost', () => {
  expect(shown('[Status]: done\n\n[1]: https://example.com\n\nText', true).map(token => token.raw.trim())).toEqual(['[Status]: done', 'Text'])
})
