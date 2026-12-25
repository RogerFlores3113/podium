import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ToolPart } from '../../api/types'
import { duration } from '../../core/format'
import { useSlot } from '../../core/registry'
import { Lines } from '../../markdown/code'
import { Markdown } from '../../markdown/render'
import { Button } from '../../ui/button'
import { Guard } from '../../ui/guard'
import { hasMore, lineOf, summary, type Step } from '../steps'
import { Fold } from './fold'
import { FileView, Links } from './parts'

const SOON_MS = 3000
const QUIET_MS = 120_000

/** Everything a model did between two pieces of text, in one line that can be opened. */
export function Steps({ steps, isLive, since }: { steps: Step[]; isLive: boolean; since: number }) {
  const { title, note } = summary(steps, isLive)
  const files = steps.flatMap(step => (step.type === 'tool' ? step.files : []))
  return (
    <div className={isLive ? 'steps live' : 'steps'}>
      <Fold title={title} note={note} end={isLive && <Elapsed since={since} beat={steps.at(-1)} />}>
        {hasMore(steps) && (steps.length === 1 ? <Detail step={steps[0]!} isLive={isLive} /> : steps.map((step, index) => <StepView key={index} step={step} isLive={isLive && index === steps.length - 1} />))}
      </Fold>
      {files.length > 0 && (
        <div className="pieces">
          {files.map(({ file_id, name, kind, size }) => (
            <FileView key={file_id} id={file_id} name={name} kind={kind} size={size} />
          ))}
        </div>
      )}
    </div>
  )
}

function StepView({ step, isLive }: { step: Step; isLive: boolean }) {
  const { title, note } = lineOf(step)
  // Thoughts are read in one go. Everything else opens for itself.
  if (step.type === 'reasoning') return <Detail step={step} isLive={isLive} />
  return (
    <Fold title={title} note={note}>
      {step.type === 'tool' && <Detail step={step} isLive={isLive} />}
    </Fold>
  )
}

function Detail({ step, isLive }: { step: Step; isLive: boolean }): ReactNode {
  if (step.type === 'reasoning') {
    return (
      <div className="thoughts">
        <Markdown text={step.text} live={isLive} />
      </div>
    )
  }
  return step.type === 'tool' ? <ToolDetail part={step} /> : null
}

export function ToolDetail({ part }: { part: ToolPart }) {
  const fill = useSlot('toolView').find(item => item.tools.includes(part.name))
  const plain = (
    <div className="tool">
      <Sent input={part.input} />
      {part.progress && part.status === 'running' && <p className="muted">{part.progress}</p>}
      {part.output !== null && <Plain name={part.status === 'error' ? 'What went wrong' : 'What came back'} text={part.output} />}
      {part.sources.length > 0 && <Links items={part.sources} />}
    </div>
  )
  if (!fill?.view) return plain
  return (
    <Guard fallback={plain}>
      <fill.view part={part} />
    </Guard>
  )
}

/** Exactly what goes to a tool. */
export function Sent({ input }: { input: Record<string, unknown> }) {
  const text = useMemo(() => JSON.stringify(input, null, 2), [input])
  if (!Object.keys(input).length) return null
  return (
    <div className="tool-text">
      <Lines code={{ text, language: 'json', open: false }} />
    </div>
  )
}

const LONG = 4000

/** Text exactly as it came, cut when it is very long. */
export function Plain({ name, text }: { name?: string; text: string }) {
  const [isWhole, setWhole] = useState(false)
  if (!text.trim()) return null
  const isCut = text.length > LONG && !isWhole
  return (
    <div>
      {name && <div className="tool-name">{name}</div>}
      <div className="tool-text">
        <Lines code={{ text: isCut ? text.slice(0, LONG) : text, language: '', open: false }} />
      </div>
      {isCut && (
        <Button small kind="quiet" onClick={() => setWhole(true)}>
          Show all of it
        </Button>
      )}
    </div>
  )
}

/** How long it has been going on, and when nothing has arrived for long, that. `beat` changes with everything that arrives. */
export function Elapsed({ since, beat }: { since: number; beat?: unknown }) {
  const [now, setNow] = useState(() => Date.now())
  const [quiet, setQuiet] = useState(0)
  const newest = useRef(beat)
  useEffect(() => {
    newest.current = beat
  })
  useEffect(() => {
    let seen = newest.current
    let at = Date.now()
    const timer = setInterval(() => {
      if (seen !== newest.current) {
        seen = newest.current
        at = Date.now()
      }
      setNow(Date.now())
      setQuiet(Date.now() - at)
    }, 1000)
    return () => clearInterval(timer)
  }, [])
  if (quiet > QUIET_MS) return <span className="fold-note">nothing new for {duration(quiet)}</span>
  return now - since > SOON_MS ? <span className="fold-note">{duration(now - since)}</span> : null
}
