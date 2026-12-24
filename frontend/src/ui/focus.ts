import { useLayoutEffect, type RefObject } from 'react'

/** When this goes away with the focus in it, the focus moves on instead of getting lost. */
export function useFocusAfter(box: RefObject<HTMLElement | null>, moveOn: () => void): void {
  useLayoutEffect(() => {
    const own = box.current!
    return () => {
      if (!own.contains(document.activeElement)) return
      // What comes in its place is not there yet, and it may take the focus itself.
      queueMicrotask(() => {
        if (document.activeElement === document.body) moveOn()
      })
    }
  }, [box, moveOn])
}
