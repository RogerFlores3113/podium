import { useEffect, useLayoutEffect, useRef, type HTMLAttributes, type RefObject } from 'react'
import { place, type Side } from './place'

interface FloatingProps extends Omit<HTMLAttributes<HTMLDivElement>, 'onToggle'>, Side {
  /** What it belongs to: an element, or a point for a menu under the mouse. */
  anchor: HTMLElement | DOMRect
  onClose(): void
  box?: RefObject<HTMLDivElement | null>
}

/** A box above everything else. Esc, a click elsewhere, or Tab out of it closes it, and the focus goes back. */
export function Floating({ anchor, onClose, side, align, box, className = '', children, ...rest }: FloatingProps) {
  const own = useRef<HTMLDivElement>(null)
  const ref = box ?? own
  const close = useRef(onClose)
  useEffect(() => {
    close.current = onClose
  })

  useLayoutEffect(() => {
    const element = ref.current!
    const before = document.activeElement
    element.showPopover()
    const move = () => place(element, anchor instanceof HTMLElement ? anchor.getBoundingClientRect() : anchor, { side, align })
    move()
    const sizes = new ResizeObserver(move)
    sizes.observe(element)
    window.addEventListener('resize', move)
    document.addEventListener('scroll', move, { capture: true, passive: true })
    return () => {
      sizes.disconnect()
      window.removeEventListener('resize', move)
      document.removeEventListener('scroll', move, { capture: true })
      const lost = !document.activeElement || document.activeElement === document.body || element.contains(document.activeElement)
      if (lost && before instanceof HTMLElement) before.focus()
    }
  }, [anchor, side, align, ref])

  useEffect(() => {
    const element = ref.current!
    const isMine = (target: EventTarget | null) =>
      target instanceof Node && (element.contains(target) || (anchor instanceof HTMLElement && anchor.contains(target)))
    const pressed = (event: PointerEvent) => !isMine(event.target) && close.current()
    const moved = (event: FocusEvent) => !isMine(event.target) && close.current()
    const escaped = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      event.stopPropagation()
      close.current()
    }
    document.addEventListener('pointerdown', pressed, true)
    document.addEventListener('focusin', moved)
    document.addEventListener('keydown', escaped, true)
    return () => {
      document.removeEventListener('pointerdown', pressed, true)
      document.removeEventListener('focusin', moved)
      document.removeEventListener('keydown', escaped, true)
    }
  }, [anchor, ref])

  return (
    <div ref={ref} popover="manual" className={`floating ${className}`} {...rest}>
      {children}
    </div>
  )
}
