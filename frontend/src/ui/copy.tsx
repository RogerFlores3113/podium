import { useEffect, useState } from 'react'
import { toast } from '../core/toasts'
import { IconButton } from './button'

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

/** Copies, and shows for a moment that it did. */
export function CopyButton({ text, label = 'Copy', small }: { text: () => string; label?: string; small?: boolean }) {
  const [done, setDone] = useState(false)
  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setDone(false), SHOWN_MS)
    return () => clearTimeout(timer)
  }, [done])
  return <IconButton small={small} icon={done ? 'check' : 'copy'} label={done ? 'Copied' : label} onClick={async () => setDone(await copyText(text()))} />
}
