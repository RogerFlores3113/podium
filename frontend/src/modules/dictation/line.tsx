import { useEffect, useRef, useState } from 'react'
import { isComposing } from '../../core/keys'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import type { Dictation } from './dictation'

const BARS = 48
const BAR_MS = 70

/** Above the text for as long as something is dictated. */
export function Line({ dictation }: { dictation: Dictation }) {
  const phase = useStore(dictation.phase)
  const isListening = phase.name === 'listening'
  const isFailed = phase.name === 'failed'
  const canEnd = isListening || phase.name === 'starting'
  useEffect(() => dictation.shown(), [dictation])
  // Wherever the focus is: with the microphone on, Esc means that and not the reply that is being written.
  useEffect(() => {
    if (!canEnd) return
    const pressed = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented || isComposing(event) || document.querySelector('dialog[open]')) return
      event.preventDefault()
      dictation.finish()
    }
    document.addEventListener('keydown', pressed)
    return () => document.removeEventListener('keydown', pressed)
  }, [dictation, canEnd])
  return (
    <div className="dictation" role="group" aria-label="Dictation">
      {isListening && <Wave level={phase.level} />}
      <p role="status" className={isListening ? 'unseen' : phase.name}>
        {isListening ? 'Listening' : isFailed ? phase.why : phase.name === 'writing' ? 'Writing it down…' : 'Waiting for the microphone…'}
      </p>
      {isListening && <Clock since={phase.since} />}
      <div>
        <Button small onClick={() => dictation.cancel()}>
          {isFailed ? 'Discard' : 'Cancel'}
        </Button>
        {/* It stays while the words are on their way. Else the second click of a double click would hit "Cancel". */}
        {phase.name !== 'starting' && (
          <Button small kind="primary" autoFocus={isListening} busy={phase.name === 'writing'} onClick={() => dictation.goOn()}>
            {isFailed || (phase.name === 'writing' && phase.again) ? 'Try again' : 'Done'}
          </Button>
        )}
      </div>
    </div>
  )
}

/** What the microphone picks up, so that nobody speaks for minutes into one that is switched off. */
function Wave({ level }: { level(): number }) {
  const wave = useRef<HTMLSpanElement>(null)
  useEffect(() => {
    const heard = Array<number>(BARS).fill(0)
    const timer = setInterval(() => {
      heard.shift()
      heard.push(level())
      for (const [index, bar] of [...wave.current!.children].entries()) (bar as HTMLElement).style.scale = `1 ${Math.max(0.08, heard[index]!)}`
    }, BAR_MS)
    return () => clearInterval(timer)
  }, [level])
  return (
    <span ref={wave} className="wave" aria-hidden>
      {Array.from({ length: BARS }, (_, index) => (
        <i key={index} />
      ))}
    </span>
  )
}

function Clock({ since }: { since: number }) {
  const [now, setNow] = useState(since)
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const seconds = Math.round((now - since) / 1000)
  return (
    <span className="muted clock" aria-hidden>
      {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, '0')}
    </span>
  )
}
