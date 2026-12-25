import { useEffect, useRef, useState, type CSSProperties, type RefObject } from 'react'
import type { Code } from '../../core/module'
import { useStore } from '../../core/store'
import { shownTheme } from '../../core/theme'
import { Lines } from '../../markdown/code'
import { Button, IconButton } from '../../ui/button'
import { CopyButton } from '../../ui/copy'
import { Dialog } from '../../ui/dialog'
import { saveBlob } from '../../ui/save'
import { draw, pictureOf } from './draw'

interface Picture {
  address: string
  width: number
  height: number
}

/** Drawn a little before it can be seen. */
const NEAR = '600px'

/** The diagram, or its code while it is not drawn yet, when it has a mistake, or when somebody wants to see it. */
export function Diagram({ code }: { code: Code }) {
  const { text } = code
  const box = useRef<HTMLDivElement>(null)
  const isNear = useNear(box)
  const theme = useStore(shownTheme)
  const [picture, setPicture] = useState<Picture | null>(null)
  const [problem, setProblem] = useState('')
  const [isCode, setCode] = useState(false)
  const [isLarge, setLarge] = useState(false)

  useEffect(() => {
    if (!isNear) return
    let address = ''
    let isOver = false
    draw(text, theme).then(
      ({ svg, width, height }) => {
        if (isOver) return
        address = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }))
        setPicture({ address, width, height })
        setProblem('')
      },
      (error: unknown) => isOver || setProblem(error instanceof Error ? error.message : String(error)),
    )
    return () => {
      isOver = true
      URL.revokeObjectURL(address)
    }
  }, [isNear, text, theme])

  const shown = !isCode && !problem ? picture : null
  // Nothing in an SVG that is shown as a picture can run or load anything.
  const image = picture && (
    <div className="diagram" style={{ '--natural': `${picture.width}px` } as CSSProperties}>
      <img src={picture.address} width={picture.width} height={picture.height} alt="Diagram" />
    </div>
  )
  return (
    <div ref={box} className="code">
      <div className="code-head">
        <span>{shown ? 'diagram' : 'mermaid'}</span>
        <div className="code-actions">
          {picture && !problem && (
            <Button small kind="quiet" onClick={() => setCode(!isCode)}>
              {isCode ? 'Diagram' : 'Code'}
            </Button>
          )}
          {shown && <IconButton small icon="expand" label="Show larger" onClick={() => setLarge(true)} />}
          {shown && <IconButton small icon="download" label="Download as a picture" onClick={async () => saveBlob('diagram.png', await pictureOf(shown.address, shown))} />}
          <CopyButton small label="Copy the code" text={() => text} />
        </div>
      </div>
      {shown ? image : <Lines code={code} />}
      {problem && (
        <p className="diagram-problem" role="status">
          This diagram cannot be drawn. {firstLine(problem)}
        </p>
      )}
      {isLarge && (
        <Dialog title="Diagram" className="diagram-large" onClose={() => setLarge(false)} actions={<Button onClick={() => setLarge(false)}>Close</Button>}>
          {image}
        </Dialog>
      )}
    </div>
  )
}

/** Mermaid says in the first line where the mistake is. After that it repeats the code. */
const firstLine = (problem: string) => problem.split('\n')[0]!.slice(0, 200).replace(/:$/, '.')

/** Whether the element has come close to the part of the page that can be seen. It stays true from then on. */
function useNear(of: RefObject<HTMLElement | null>): boolean {
  const [isNear, setNear] = useState(typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    if (isNear) return
    const observer = new IntersectionObserver(([entry]) => entry!.isIntersecting && setNear(true), { scrollMargin: NEAR })
    observer.observe(of.current!)
    return () => observer.disconnect()
  }, [isNear, of])
  return isNear
}
