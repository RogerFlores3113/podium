export interface Follow {
  /** To the end, and on with it while more is written. */
  toEnd(): void
  /** To this place, and it stays there. */
  stay(top: number): void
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
  let last = scroller.scrollTop
  let told = true
  const gap = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight
  const below = () => (lastOf()?.getBoundingClientRect().bottom ?? 0) - scroller.getBoundingClientRect().bottom
  const tell = () => {
    const atEnd = on || gap() <= NEAR || below() <= NEAR
    if (atEnd !== told) onChange((told = atEnd))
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
    if (on && !isSelecting()) go(scroller.scrollHeight)
    last = scroller.scrollTop // when older messages were put above, the browser has moved it, not the reader
    tell()
  })
  sizes.observe(content)
  sizes.observe(scroller)

  const scrolled = () => {
    const top = scroller.scrollTop
    if (top < last - 1 && gap() > 4) on = false // up, and not because the chat got shorter
    else if (top > last && gap() <= NEAR) on = true
    last = top
    tell()
  }
  // Setting scrollTop can end a wheel movement that has just begun, so let go before its first pixel.
  const wheeled = (event: WheelEvent) => {
    if (event.deltaY >= 0 || scroller.scrollHeight <= scroller.clientHeight) return
    on = false
    tell()
  }
  scroller.addEventListener('scroll', scrolled, { passive: true })
  scroller.addEventListener('wheel', wheeled, { passive: true })

  return {
    toEnd() {
      on = true
      go(scroller.scrollHeight)
      tell()
    },
    stay(top) {
      on = false
      go(top)
      tell()
    },
    stop() {
      sizes.disconnect()
      scroller.removeEventListener('scroll', scrolled)
      scroller.removeEventListener('wheel', wheeled)
    },
  }
}
