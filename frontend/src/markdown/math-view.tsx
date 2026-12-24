import { use, useLayoutEffect, useRef, useState } from 'react'
import { Live } from './live'

type Library = typeof import('katex').default
let library: Library | null = null

async function load(): Promise<Library> {
  const [katex] = await Promise.all([import('katex'), import('katex/dist/katex.min.css')])
  return (library = katex.default)
}

/** Longer maths comes from a stuck model, and drawing it would hold up the page. */
const LONGEST = 5000

/**
 * Maths as people write it by hand. Its source stands there until the library is loaded, and while it is written.
 * The source is also what gets selected: the drawing holds everything twice, in the order it is drawn.
 */
export function MathView({ source, block = false, ended = true }: { source: string; block?: boolean; ended?: boolean }) {
  const live = use(Live)
  const isPlain = (live && !ended) || source.length > LONGEST
  const place = useRef<HTMLSpanElement>(null)
  const [katex, setKatex] = useState(() => library)
  useLayoutEffect(() => {
    if (isPlain) return
    if (!katex) {
      load().then(
        loaded => setKatex(() => loaded),
        () => {}, // the source stays, which can be read as well
      )
      return
    }
    try {
      katex.render(source, place.current!, { displayMode: block, throwOnError: false, errorColor: 'currentcolor', strict: 'ignore', maxSize: 20, maxExpand: 500 })
    } catch {
      place.current!.textContent = source // thousands of nested brackets overflow the stack
    }
  }, [katex, source, block, isPlain])

  const className = block ? 'math block' : 'math'
  if (isPlain || !katex) return <code className={`${className} source`}>{source}</code>
  return (
    <span className={className}>
      <span className="math-text" aria-hidden>
        {block ? `$$${source}$$` : `$${source}$`}
      </span>
      <span ref={place} className="math-drawn" />
    </span>
  )
}
