import { use, useLayoutEffect, useRef, useState } from 'react'
import { Live } from './live'

type Library = typeof import('katex').default
let library: Library | null = null

async function load(): Promise<Library> {
  const [katex] = await Promise.all([import('katex'), import('katex/dist/katex.min.css')])
  return (library = katex.default)
}

/** Maths as people write it by hand. Its source stands there until the library is loaded, and while it is written. */
export function MathView({ source, block = false, ended = true }: { source: string; block?: boolean; ended?: boolean }) {
  const open = use(Live) && !ended
  const place = useRef<HTMLSpanElement>(null)
  const [katex, setKatex] = useState(() => library)
  useLayoutEffect(() => {
    if (open) return
    if (!katex) {
      load().then(
        loaded => setKatex(() => loaded),
        () => {}, // the source stays, which can be read as well
      )
      return
    }
    katex.render(source, place.current!, { displayMode: block, throwOnError: false, errorColor: 'currentcolor', strict: 'ignore', maxSize: 20, maxExpand: 500 })
  }, [katex, source, block, open])

  const className = block ? 'math block' : 'math'
  if (open || !katex) return <code className={`${className} source`}>{source}</code>
  return <span ref={place} className={className} />
}
