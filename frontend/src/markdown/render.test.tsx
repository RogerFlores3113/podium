import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, expect, test, vi } from 'vitest'
import { me } from '../core/me'
import { modules, register } from '../core/registry'
import { someone } from '../testing/people'
import { perBox, splitLines } from './code'
import { coloursOf, loadColours } from './highlight'
import { Markdown } from './render'

beforeEach(() => {
  me.set(someone())
  modules.set([])
})

test('Markdown becomes headings, lists, tables and quotes', () => {
  render(<Markdown text={'## Plan\n\n1. first\n2. second\n\n- [x] done\n- [ ] open\n\n| a | b |\n|---|--:|\n| 1 | 2<br>3 |\n\n> quote'} />)
  expect(screen.getByRole('heading', { level: 3 }).textContent).toBe('Plan')
  expect(within(screen.getAllByRole('list')[0]!).getAllByRole('listitem')).toHaveLength(2)
  expect(screen.getAllByRole<HTMLInputElement>('checkbox').map(box => box.checked)).toEqual([true, false])
  expect(screen.getByRole('columnheader', { name: 'b' }).style.textAlign).toBe('right')
  expect(screen.getByRole('cell', { name: '23' }).querySelector('br')).toBeTruthy()
  expect(screen.getByText('quote').closest('blockquote')).toBeTruthy()
})

test('headings follow the title of the message without leaving a level out, whatever the first one is', () => {
  const { container } = render(<Markdown text={'### First\n\n#### Below\n\n# Higher\n\n> ##### In a quote'} />)
  expect([...container.querySelectorAll('h1, h2, h3, h4, h5, h6')].map(({ tagName, className }) => [tagName, className])).toEqual([
    ['H3', 'h3'],
    ['H4', 'h4'],
    ['H3', 'h1'],
    ['H5', 'h5'],
  ])
})

test('HTML is shown, never run', () => {
  const { container } = render(<Markdown text={'<img src=x onerror=alert(1)>\n\nhi <b>there</b> &amp; &copy; &lt;'} />)
  expect(container.querySelector('img, b')).toBeNull()
  expect(container.textContent).toContain('<img src=x onerror=alert(1)>')
  expect(container.textContent).toContain('<b>there</b> & © <')
})

test('only links that lead somewhere safe are links', () => {
  render(<Markdown text={'[bad](javascript:alert(1)) [data](data:text/html,x) [own](/settings) [good](https://example.com/a)'} />)
  const link = screen.getByRole('link')
  expect(link.textContent).toBe('good')
  expect(link.getAttribute('rel')).toBe('noreferrer')
  expect(link.dataset.tip).toBe('https://example.com/a')
})

test('a picture from the web is a link, so nothing is sent by showing a reply', () => {
  const { container } = render(<Markdown text={'![chart](https://evil.example/?q=secret) ![dot](data:image/png;base64,iVBORw0KGgo=)'} />)
  expect([...container.querySelectorAll('img')].map(image => image.alt)).toEqual(['dot'])
  expect(screen.getByRole('link', { name: 'chart' })).toBeTruthy()
})

test('code keeps its text exactly, in boxes and with colours', async () => {
  const source = Array.from({ length: 130 }, (_, line) => `const v${line} = "a <${line}>" // note`).join('\n')
  await act(() => loadColours('js'))
  const { container } = render(<Markdown text={`\`\`\`js\n${source}\n\`\`\``} />)
  expect(container.querySelector('code')!.textContent).toBe(source)
  expect(container.querySelectorAll('.code-box')).toHaveLength(3)
  expect(container.querySelectorAll('.code-keyword')).toHaveLength(130)
})

test('code that is still written gets its colours without its last line', async () => {
  await act(() => loadColours('python'))
  const { container, rerender } = render(<Markdown live text={'```python\nimport os\nimp'} />)
  expect(container.querySelectorAll('.code-keyword')).toHaveLength(1)
  rerender(<Markdown text={'```python\nimport os\nimport re\n```'} />)
  expect(container.querySelectorAll('.code-keyword')).toHaveLength(2)
})

test('an unknown language is shown plain', async () => {
  await act(() => loadColours('klingon'))
  const { container } = render(<Markdown text={'```klingon\nqapla\n```'} />)
  expect(container.querySelector('.code')!.textContent).toBe('klingonqapla')
})

test('copying gives the code, and says so', async () => {
  const user = userEvent.setup()
  render(<Markdown text={'```\na\n\nb\n```'} />)
  await user.click(screen.getByRole('button', { name: 'Copy' }))
  expect(await navigator.clipboard.readText()).toBe('a\n\nb')
  expect(screen.getByRole('button', { name: 'Copied' })).toBeTruthy()
})

test('a module can draw a language, but only once the code is complete, and its mistakes show the code', () => {
  vi.spyOn(console, 'error').mockImplementation(() => {})
  const Diagram = ({ code }: { code: { text: string } }) => {
    if (code.text === 'broken') throw new Error('no')
    return <p>Drawn: {code.text}</p>
  }
  act(() => register({ id: 'diagrams', name: 'Diagrams', about: '', fills: { code: [{ languages: ['mermaid'], view: Diagram }] } }))
  const { container, rerender } = render(<Markdown live text={'```mermaid\ngraph'} />)
  expect(container.querySelector('.code')).toBeTruthy()
  rerender(<Markdown text={'```mermaid\ngraph\n```'} />)
  expect(screen.getByText('Drawn: graph')).toBeTruthy()
  rerender(<Markdown text={'```mermaid\nbroken\n```'} />)
  expect(container.querySelector('.code')!.textContent).toContain('broken')
})

test('maths is drawn when it is complete, and its source stands there before', async () => {
  const { container, rerender } = render(<Markdown live text={'$$\nx^2'} />)
  expect(container.querySelector('.math.source')!.textContent).toBe('x^2')
  rerender(<Markdown text={'$$\nx^2\n$$\n\nand $y$'} />)
  await waitFor(() => expect(container.querySelectorAll('.katex')).toHaveLength(2))
  expect(container.querySelector('math')).toBeTruthy()
})

test('nesting without end does not crash the page', () => {
  const { container } = render(<Markdown text={'> '.repeat(4000) + 'x'} />)
  expect(container.querySelectorAll('blockquote').length).toBeLessThan(30)
})

test('of 2,000 lines of code only the last few are drawn again while it grows', () => {
  const lines = (count: number) => Array.from({ length: count }, (_, line) => `line ${line}`).join('\n')
  const { container, rerender } = render(<Markdown text={`\`\`\`text\n${lines(2000)}`} live />)
  const before = [...container.querySelectorAll('.code-box')].map(box => box.firstChild)
  rerender(<Markdown text={`\`\`\`text\n${lines(2001)}`} live />)
  const after = [...container.querySelectorAll('.code-box')]
  expect(container.querySelector('code')!.textContent).toBe(lines(2001))
  expect([before.length, after.length]).toEqual([40, 41])
  expect(after.slice(0, 39).every((box, index) => box.firstChild === before[index])).toBe(true)
})

test('lines are put into boxes that make the same text again', () => {
  for (const text of ['', 'a', 'a\n', 'a\nb', 'a\nb\n', 'a\nb\nc\n\n']) {
    expect(splitLines(text, 2).join('')).toBe(text)
  }
  expect(splitLines('a\nb\nc', 2)).toEqual(['a\nb\n', 'c'])
})

test('colours that span two boxes are cut where the box ends', () => {
  expect(perBox([[1, 5, 'string']], ['ab\n', 'cd'])).toEqual([[[1, 3, 'string']], [[0, 2, 'string']]])
  expect(perBox([], ['a'])).toEqual([[]])
})

test('places are read from the HTML of the library, entities count as one letter', () => {
  expect(coloursOf('<span class="hljs-keyword">if</span> a &lt; <span class="hljs-string">&quot;b&quot;</span>')).toEqual([
    [0, 2, 'keyword'],
    [7, 10, 'string'],
  ])
  expect(coloursOf('plain')).toEqual([])
})

test('tasks with empty lines between them have their boxes too', () => {
  const { container } = render(<Markdown text={'- [x] done\n\n- [ ] open'} />)
  expect(screen.getAllByRole<HTMLInputElement>('checkbox').map(box => box.checked)).toEqual([true, false])
  expect(container.textContent).toBe('doneopen')
})

test('an address with &amp; in it leads where it should, and an unknown entity stays', () => {
  render(<Markdown text={'[a](https://example.com/?a=1&amp;b=2) &constructor; [b](javascript&colon;alert(1))'} />)
  expect(screen.getAllByRole('link').map(link => link.getAttribute('href'))).toEqual(['https://example.com/?a=1&b=2'])
  expect(screen.getByText(/&constructor;/)).toBeTruthy()
})

test('lists, quotes and tables take the direction of their words', () => {
  const { container } = render(<Markdown text={'- واحد\n\n> اقتباس\n\n| اسم |\n|---|\n| واحد |'} />)
  expect([...container.querySelectorAll('ul, blockquote, table')].map(element => element.getAttribute('dir'))).toEqual(['auto', 'auto', 'auto'])
})

test('maths that overflows the stack is shown as its source', async () => {
  const { container } = render(<Markdown text={`$x$ and $${'{'.repeat(2400)}y${'}'.repeat(2400)}$`} />)
  await waitFor(() => expect(container.querySelector('.katex')).toBeTruthy())
  expect(container.querySelector('.prose')!.textContent).toContain('{{{y}}}')
})

test('the source of maths is there to be selected and copied', async () => {
  const { container } = render(<Markdown text={'So $\\frac{a}{b}$.'} />)
  await waitFor(() => expect(container.querySelector('.katex')).toBeTruthy())
  expect(container.querySelector('.math-text')!.textContent).toBe('$\\frac{a}{b}$')
})

test('code inside of code does not end it while it is written', () => {
  act(() => register({ id: 'm', name: 'M', about: '', fills: { codeAction: [{ id: 'run', name: 'Run', icon: 'play', when: code => !code.open, run: () => {} }] } }))
  const { rerender } = render(<Markdown live text={'````md\n```js\na\n```\n'} />)
  expect(screen.queryByRole('button', { name: 'Run' })).toBeNull()
  rerender(<Markdown live text={'````md\n```js\na\n```\n````\n'} />)
  expect(screen.getByRole('button', { name: 'Run' })).toBeTruthy()
})
