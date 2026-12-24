import { useState, type DragEvent } from 'react'

const hasFiles = (data: DataTransfer | null) => data?.types.includes('Files') ?? false

/** Files can be dropped anywhere on the element that gets `events`. `isOver` while they are above it. */
export function useDrop(take: ((data: DataTransfer) => void) | null) {
  const [isOver, setOver] = useState(false)
  return {
    isOver,
    events: {
      onDragOver(event: DragEvent) {
        if (!take || !hasFiles(event.dataTransfer)) return
        event.preventDefault()
        setOver(true)
      },
      onDragLeave(event: DragEvent) {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false)
      },
      onDrop(event: DragEvent) {
        setOver(false)
        if (!take || !hasFiles(event.dataTransfer)) return
        event.preventDefault()
        take(event.dataTransfer)
      },
    },
  }
}

/** A file that misses its place must not replace Podium in the window. Gives back what ends it. */
export function refuseStrayFiles(): () => void {
  const refuse = (event: globalThis.DragEvent) => {
    if (event.defaultPrevented || !hasFiles(event.dataTransfer)) return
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
