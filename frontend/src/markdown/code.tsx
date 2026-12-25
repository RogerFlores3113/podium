import { memo, use, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { Code } from '../core/module'
import { useSlot } from '../core/registry'
import { Button } from '../ui/button'
import { CopyButton, TickButton } from '../ui/copy'
import { Guard } from '../ui/guard'
import { useColours, type Colour } from './highlight'
import { Live } from './live'

/** A piece of code with its language, and what can be done with it. */
export const CodeBlock = memo(function CodeBlock({ text, language, ended }: { text: string; language: string; ended: boolean }) {
  const open = use(Live) && !ended
  const code = useMemo<Code>(() => ({ text, language, open }), [text, language, open])
  const drawn = useSlot('code').find(fill => fill.languages.includes(language))
  const actions = useSlot('codeAction').filter(action => action.when?.(code) ?? true)
  const plain = (
    <div className="code">
      <div className="code-head">
        <span>{language || 'text'}</span>
        <div className="code-actions">
          {actions.map(action =>
            action.words ? (
              <Button key={action.id} small kind="quiet" onClick={() => void action.run(code)}>
                {action.name}
              </Button>
            ) : (
              <TickButton key={action.id} small icon={action.icon} label={action.name} run={() => action.run(code)} />
            ),
          )}
          <CopyButton small text={() => text} />
        </div>
      </div>
      <Lines code={code} />
    </div>
  )
  if (!drawn || open) return plain
  return (
    <Guard fallback={plain} retry={text}>
      <drawn.view code={code} />
    </Guard>
  )
})

/** Lines in one box. The browser lays out a whole box again for every letter, so one long box would get slower and slower. */
const BOX = 50
/** Colours are found again this often while code is written, less often when finding them is slow, and once at the end. */
const COLOUR_MS = 400

/** Only the lines, for places with their own frame. */
export const Lines = memo(function Lines({ code: { text, language, open } }: { code: Code }) {
  const coloursOf = useColours(language)
  const boxes = useMemo(() => splitLines(text, BOX), [text])
  const final = useMemo(() => (coloursOf && !open ? perBox(coloursOf(text), splitLines(text, BOX)) : null), [coloursOf, open, text])
  const [sofar, setSofar] = useState<Colour[][]>([])
  const written = useRef(text)
  useEffect(() => {
    written.current = text
  })
  useEffect(() => {
    if (!coloursOf || !open) return
    let timer = 0
    const colour = () => {
      const started = performance.now()
      // Without the last line: half of it would change its colours with every letter.
      const whole = written.current.slice(0, written.current.lastIndexOf('\n') + 1)
      setSofar(perBox(coloursOf(whole), splitLines(whole, BOX)))
      timer = window.setTimeout(colour, Math.max(COLOUR_MS, 20 * (performance.now() - started)))
    }
    colour()
    return () => clearTimeout(timer)
  }, [coloursOf, open])

  const colours = final ?? sofar
  return (
    // The keyboard has to be able to scroll it.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <pre tabIndex={0}>
      <code>
        {boxes.map((lines, index) => (
          <Box key={index} text={lines} colours={colours[index]} />
        ))}
      </code>
    </pre>
  )
})

const Box = memo(
  function Box({ text, colours = [] }: { text: string; colours?: Colour[] }) {
    const pieces: ReactNode[] = []
    let at = 0
    for (const [from, to, name] of colours) {
      if (from > at) pieces.push(text.slice(at, from))
      pieces.push(
        <span key={from} className={`code-${name}`}>
          {text.slice(from, to)}
        </span>,
      )
      at = to
    }
    if (at < text.length) pieces.push(text.slice(at))
    return <span className="code-box">{pieces}</span>
  },
  (before, after) => before.text === after.text && sameColours(before.colours, after.colours),
)

function sameColours(a: Colour[] = [], b: Colour[] = []): boolean {
  return a === b || (a.length === b.length && a.every(([from, to, name], index) => from === b[index]![0] && to === b[index]![1] && name === b[index]![2]))
}

/** The text in boxes of `size` lines. Together they are the text again. */
export function splitLines(text: string, size: number): string[] {
  const boxes: string[] = []
  let from = 0
  let lines = 0
  for (let end = text.indexOf('\n'); end !== -1; end = text.indexOf('\n', end + 1)) {
    if (++lines % size) continue
    boxes.push(text.slice(from, end + 1))
    from = end + 1
  }
  return from < text.length || !boxes.length ? [...boxes, text.slice(from)] : boxes
}

/** One list of colours for every box, counted from the start of the box. */
export function perBox(colours: Colour[], boxes: string[]): Colour[][] {
  const found: Colour[][] = boxes.map(() => [])
  let index = 0
  let start = 0
  for (const [first, to, name] of colours) {
    let from = first
    while (from < to && index < boxes.length) {
      const end = start + boxes[index]!.length
      if (from >= end) {
        start = end
        index++
        continue
      }
      const until = Math.min(to, end)
      found[index]!.push([from - start, until - start, name])
      from = until
    }
  }
  return found
}
