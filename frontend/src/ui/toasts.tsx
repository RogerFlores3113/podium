import { useEffect, useLayoutEffect, useRef, useState, type FocusEvent } from 'react'
import { useStore } from '../core/store'
import { dismiss, toasts, type Toast } from '../core/toasts'
import { Button, IconButton } from './button'

const SHORT_MS = 6_000
const LONG_MS = 12_000 // something went wrong, or can still be undone

/** The messages in the corner. Once, near the root. */
export function Toasts() {
  const box = useRef<HTMLDivElement>(null)
  const shown = useStore(toasts)
  useLayoutEffect(() => {
    if (!shown.length) return
    // Shown again for every new one, so it lies above a dialog that opened in the meantime.
    box.current!.hidePopover()
    box.current!.showPopover()
  }, [shown])
  return (
    <div ref={box} popover="manual" className="toasts" role="status" aria-live="polite">
      {shown.map(item => (
        <Item key={item.id} item={item} />
      ))}
    </div>
  )
}

function Item({ item }: { item: Toast }) {
  const box = useRef<HTMLDivElement>(null)
  const before = useRef<EventTarget>(null)
  const [held, setHeld] = useState(false)
  // It leaves with the button that was pressed. The focus goes back to where it came from.
  useLayoutEffect(() => {
    const element = box.current!
    return () => {
      if (element.contains(document.activeElement) && before.current instanceof HTMLElement) before.current.focus()
    }
  }, [])
  useEffect(() => {
    if (held || item.stays) return
    const timer = setTimeout(() => dismiss(item.id), item.bad || item.action ? LONG_MS : SHORT_MS)
    return () => clearTimeout(timer)
  }, [held, item])
  const entered = ({ currentTarget, relatedTarget }: FocusEvent<HTMLDivElement>) => {
    setHeld(true)
    if (!currentTarget.contains(relatedTarget)) before.current = relatedTarget
  }
  const hold = { onPointerEnter: () => setHeld(true), onPointerLeave: () => setHeld(false), onFocus: entered, onBlur: () => setHeld(false) }
  return (
    <div ref={box} className={`toast ${item.bad ? 'bad' : ''}`} {...hold}>
      <p>{item.text}</p>
      {item.action && (
        <Button small onClick={() => dismiss(item.id, true)}>
          {item.action.name}
        </Button>
      )}
      <IconButton icon="close" label="Close" small onClick={() => dismiss(item.id)} />
    </div>
  )
}
