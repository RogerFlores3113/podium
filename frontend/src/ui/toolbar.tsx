import { useLayoutEffect, useRef, type FocusEvent, type KeyboardEvent, type ReactNode } from 'react'

/** Buttons that count as one stop of the Tab key. Arrow keys move between them. */
export function Toolbar({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const at = useRef(0)
  // Only its own buttons: a menu that is open belongs to itself.
  const buttons = () => [...box.current!.querySelectorAll<HTMLButtonElement>(':scope > button:not(:disabled)')]
  const mark = () => {
    const all = buttons()
    at.current = Math.max(0, Math.min(at.current, all.length - 1))
    for (const [index, button] of all.entries()) button.tabIndex = index === at.current ? 0 : -1
  }
  useLayoutEffect(mark)

  const move = (event: KeyboardEvent) => {
    const all = buttons()
    const now = all.indexOf(event.target as HTMLButtonElement)
    const next = { ArrowRight: now + 1, ArrowLeft: now - 1, Home: 0, End: -1 }[event.key]
    if (now < 0 || next === undefined) return
    event.preventDefault()
    all.at(next % all.length)!.focus()
  }
  const entered = (event: FocusEvent) => {
    const now = buttons().indexOf(event.target as HTMLButtonElement)
    if (now < 0) return
    at.current = now
    mark()
  }
  return (
    // The focus is always on one of the buttons, never on the bar.
    // oxlint-disable-next-line jsx-a11y/interactive-supports-focus
    <div ref={box} role="toolbar" aria-label={label} className={className} onKeyDown={move} onFocus={entered}>
      {children}
    </div>
  )
}
