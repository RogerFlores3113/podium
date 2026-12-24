export interface Side {
  /** Where there is more room is used when it does not fit. */
  side?: 'below' | 'above'
  align?: 'start' | 'end'
}

const EDGE = 8
const GAP = 6

/** Puts a floating box next to what it belongs to, inside of the window. */
export function place(box: HTMLElement, anchor: DOMRect, { side = 'below', align = 'start' }: Side = {}): void {
  const { innerWidth: width, innerHeight: height } = window
  const room = { below: height - anchor.bottom - GAP - EDGE, above: anchor.top - GAP - EDGE }
  const other = side === 'below' ? 'above' : 'below'
  box.style.maxHeight = ''
  const chosen = room[side] < box.offsetHeight && room[other] > room[side] ? other : side
  const left = align === 'end' ? anchor.right - box.offsetWidth : anchor.left
  // Held at the edge next to the anchor, so it stays there when the content grows or shrinks.
  box.style.top = chosen === 'below' ? `${anchor.bottom + GAP}px` : 'auto'
  box.style.bottom = chosen === 'above' ? `${height - anchor.top + GAP}px` : 'auto'
  box.style.left = `${Math.max(EDGE, Math.min(left, width - box.offsetWidth - EDGE))}px`
  box.style.maxHeight = `${Math.max(120, room[chosen])}px`
}
