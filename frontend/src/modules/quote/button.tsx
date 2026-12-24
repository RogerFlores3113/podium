import { useEffect, useState } from 'react'
import { pieceOf } from '../../chat/message-box'
import { current } from '../../chat/open'
import { makeRoom } from '../../core/layout'
import { Button } from '../../ui/button'
import { place } from '../../ui/place'

const LONGEST = 10_000

export interface Selected {
  text: string
  box: DOMRect
}

/** What is selected in the messages or in the panel, when there is a message box to put it into. */
export function selected(): Selected | null {
  const selection = getSelection()
  if (!current.get() || !selection || selection.isCollapsed) return null
  const range = selection.getRangeAt(0)
  const around = range.commonAncestorContainer
  const element = around instanceof Element ? around : around.parentElement
  if (!element?.closest('.transcript, .panel')) return null
  const text = selection.toString().trim().slice(0, LONGEST)
  return text ? { text, box: range.getBoundingClientRect() } : null
}

export function quote(text: string): void {
  const { composer } = current.get()!
  makeRoom()
  composer.add(pieceOf({ type: 'quote', text, message_id: null }))
  getSelection()?.removeAllRanges()
  composer.focus()
}

/** Appears next to a selection as soon as it is made. */
export function QuoteButton() {
  const [found, setFound] = useState<Selected | null>(null)
  useEffect(() => {
    const look = () => setFound(selected())
    // A click empties the selection only after the pointer is up.
    const lookSoon = () => void setTimeout(look)
    const hide = () => setFound(null)
    const changed = () => getSelection()?.isCollapsed && hide()
    const pressed = (event: KeyboardEvent) => event.shiftKey && look()
    document.addEventListener('pointerup', lookSoon)
    document.addEventListener('keyup', pressed)
    document.addEventListener('selectionchange', changed)
    document.addEventListener('scroll', hide, { capture: true, passive: true })
    return () => {
      document.removeEventListener('pointerup', lookSoon)
      document.removeEventListener('keyup', pressed)
      document.removeEventListener('selectionchange', changed)
      document.removeEventListener('scroll', hide, { capture: true })
    }
  }, [])
  if (!found) return null
  const put = (element: HTMLElement | null) => {
    if (!element) return
    element.showPopover()
    place(element, found.box, { side: 'above' })
  }
  return (
    // Pressing it must not take the selection away before it is read.
    <div key={found.text} ref={put} popover="manual" className="floating quote-spot" onPointerDown={event => event.preventDefault()}>
      <Button
        small
        kind="quiet"
        onClick={() => {
          quote(found.text)
          setFound(null)
        }}
      >
        Quote
      </Button>
    </div>
  )
}
