import { useEffect, useRef } from 'react'
import { place } from './place'

const WAIT_MS = 450

/** One tip for the whole window. Any element with `data-tip` gets it, on hover and on keyboard focus. */
export function Tips() {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const tip = box.current!
    let timer = 0
    let shownAt = 0
    let owner: HTMLElement | null = null
    const hide = () => {
      clearTimeout(timer)
      if (owner) shownAt = performance.now()
      owner = null
      tip.hidePopover()
    }
    const show = (element: HTMLElement) => {
      if (!element.isConnected || element.getAttribute('aria-expanded') === 'true') return
      tip.textContent = element.dataset.tip!
      if (element.dataset.keys) tip.append(Object.assign(document.createElement('kbd'), { textContent: element.dataset.keys }))
      tip.showPopover()
      place(tip, element.getBoundingClientRect(), { side: 'below' })
      const { left, width } = element.getBoundingClientRect()
      const middle = left + width / 2 - tip.offsetWidth / 2
      tip.style.left = `${Math.max(8, Math.min(middle, innerWidth - tip.offsetWidth - 8))}px`
      owner = element
    }
    const over = (event: Event) => {
      const element = (event.target as Element).closest?.<HTMLElement>('[data-tip]') ?? null
      if (element === owner) return
      hide()
      if (!element) return
      const byKeyboard = event.type === 'focusin'
      if (byKeyboard && !element.matches(':focus-visible')) return
      if (event instanceof PointerEvent && event.pointerType === 'touch') return
      // The next button of a row shows its tip at once.
      const wait = performance.now() - shownAt < 300 ? 0 : WAIT_MS
      timer = window.setTimeout(() => show(element), wait)
    }
    const gone = ['pointerdown', 'keydown', 'focusout', 'scroll'] as const
    document.addEventListener('pointerover', over)
    document.addEventListener('focusin', over)
    for (const name of gone) document.addEventListener(name, hide, true)
    return () => {
      hide()
      document.removeEventListener('pointerover', over)
      document.removeEventListener('focusin', over)
      for (const name of gone) document.removeEventListener(name, hide, true)
    }
  }, [])
  return <div ref={box} className="tip" popover="manual" aria-hidden="true" />
}
