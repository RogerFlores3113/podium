import { useEffect, useState } from 'react'
import { toast } from '../core/toasts'
import { IconButton } from './button'
import type { IconName } from './icon'

const SHOWN_MS = 1500

/** Puts text on the clipboard. False when the browser does not let us. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    toast('Your browser did not allow copying.', { bad: true })
    return false
  }
}

/** A button that shows a tick for a moment when `run` gives back true. */
export function TickButton({ icon, label, small, run, done: after = 'Done' }: {
  icon: IconName
  label: string
  /** The label while the tick is there. */
  done?: string
  small?: boolean
  run(anchor: HTMLElement): unknown
}) {
  const [done, setDone] = useState(false)
  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setDone(false), SHOWN_MS)
    return () => clearTimeout(timer)
  }, [done])
  return <IconButton small={small} icon={done ? 'check' : icon} label={done ? after : label} onClick={async event => setDone((await run(event.currentTarget)) === true)} />
}

export function CopyButton({ text, label = 'Copy', small }: { text: () => string; label?: string; small?: boolean }) {
  return <TickButton small={small} icon="copy" label={label} done="Copied" run={() => copyText(text())} />
}
