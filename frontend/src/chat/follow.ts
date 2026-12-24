export interface Follow {
  /** To the end, and on with it while more is written. */
  toEnd(): void
  /** To this message, so far below the upper edge. It stays there while others are added above or get their real height. */
  stay(row: Element, offset: number): void
  stop(): void
}

const NEAR = 24

/**
 * Keeps the end of a chat in view, from when the reader goes there until they move up.
 * Nothing moves smoothly: that would never catch up with a fast reply.
 * `lastOf` finds what counts as the end when `content` goes on with empty space below it.
 */
export function follow(
  scroller: HTMLElement,
  content: HTMLElement,
  onChange: (atEnd: boolean) => void,
  lastOf: () => Element | null = () => content,
): Follow {
  let on = false
  let kept: { row: Element; offset: number } | null = null
  let last = scroller.scrollTop
  let height = scroller.scrollHeight
  let told = true
  const gap = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight
  const below = () => (lastOf()?.getBoundingClientRect().bottom ?? 0) - scroller.getBoundingClientRect().bottom
  const tell = () => {
    const atEnd = on || gap() <= NEAR || below() <= NEAR
    if (atEnd !== told) onChange((told = atEnd))
  }
  const hold = () => {
    if (!kept?.row.isConnected) return
    const away = kept.row.getBoundingClientRect().top - scroller.getBoundingClientRect().top - kept.offset
    if (Math.abs(away) > 1) go(scroller.scrollTop + away)
  }
  const go = (top: number) => {
    scroller.scrollTop = top
    last = scroller.scrollTop
  }
  // Text must not move away under a selection.
  const isSelecting = () => {
    const selection = getSelection()
    return Boolean(selection && !selection.isCollapsed && content.contains(selection.anchorNode))
  }

  // Runs after the layout and before anything is drawn, so nobody sees the chat in the wrong place.
  const sizes = new ResizeObserver(() => {
    if (!isSelecting()) {
      if (on) go(scroller.scrollHeight)
      else hold()
    }
    last = scroller.scrollTop // when older messages were put above, the browser has moved it, not the reader
    height = scroller.scrollHeight
    tell()
  })
  sizes.observe(content)
  sizes.observe(scroller)

  const scrolled = () => {
    const top = scroller.scrollTop
    // Together with another height it is the browser again, after messages that came into view got their real size.
    if (Math.abs(top - last) > 1 && scroller.scrollHeight === height) kept = null
    height = scroller.scrollHeight
    if (top < last - 1 && gap() > 4) on = false // up, and not because the chat got shorter
    else if (top > last && gap() <= NEAR) on = true
    last = top
    tell()
  }
  // Setting scrollTop can end a wheel movement that has just begun, so let go before its first pixel.
  const wheeled = (event: WheelEvent) => {
    if (scroller.scrollHeight <= scroller.clientHeight) return
    if (event.deltaY) kept = null
    if (event.deltaY >= 0) return
    on = false
    tell()
  }
  scroller.addEventListener('scroll', scrolled, { passive: true })
  scroller.addEventListener('wheel', wheeled, { passive: true })

  return {
    toEnd() {
      kept = null
      on = true
      go(scroller.scrollHeight)
      tell()
    },
    stay(row, offset) {
      on = false
      kept = { row, offset }
      hold()
      tell()
    },
    stop() {
      sizes.disconnect()
      scroller.removeEventListener('scroll', scrolled)
      scroller.removeEventListener('wheel', wheeled)
    },
  }
}
