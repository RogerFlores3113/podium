import { useState, type DragEvent } from 'react'

const FILES = 'Files' // as browsers call them
const has = (data: DataTransfer | null, type = FILES) => data?.types.includes(type) ?? false

/** Files, or something else of one type, can be dropped anywhere on the element that gets `events`. `isOver` while they are above it. */
export function useDrop(take: ((data: DataTransfer) => void) | null, type = FILES) {
  const [isOver, setOver] = useState(false)
  return {
    isOver,
    events: {
      onDragOver(event: DragEvent) {
        if (!take || !has(event.dataTransfer, type)) return
        event.preventDefault()
        setOver(true)
      },
      onDragLeave(event: DragEvent) {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false)
      },
      onDrop(event: DragEvent) {
        setOver(false)
        if (!take || !has(event.dataTransfer, type)) return
        event.preventDefault()
        take(event.dataTransfer)
      },
    },
  }
}

/** A file that misses its place must not replace Podium in the window. Gives back what ends it. */
export function refuseStrayFiles(): () => void {
  const refuse = (event: globalThis.DragEvent) => {
    if (event.defaultPrevented || !has(event.dataTransfer)) return
    event.preventDefault()
    event.dataTransfer!.dropEffect = 'none'
  }
  window.addEventListener('dragover', refuse)
  window.addEventListener('drop', refuse)
  return () => {
    window.removeEventListener('dragover', refuse)
    window.removeEventListener('drop', refuse)
  }
}
