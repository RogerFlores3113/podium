import { useEffect } from 'react'
import { isComposing } from '../../core/keys'
import type { Composer } from '../../core/module'
import { slot, useSlot } from '../../core/registry'
import { useDrop } from '../../ui/drop'

/** Offers something pasted or dropped to the modules. True when one of them took it. */
export const takeIn = (data: DataTransfer, composer: Composer): boolean => slot('intake').some(intake => intake.take(data, composer))

/** A place where files can be dropped into the message. */
export function useMessageDrop(composer: Composer) {
  const isTaken = useSlot('intake').length > 0
  return useDrop(isTaken ? data => takeIn(data, composer) : null)
}

/** What wants letters for itself. */
const TAKES_LETTERS = 'input, textarea, select, [contenteditable], dialog, [role=menu], [role=listbox]'

/** What is typed or pasted while nothing else on the page wants it goes into the message. */
export function useStrayTyping(composer: Composer): void {
  useEffect(() => {
    const isStray = (event: Event) => !event.defaultPrevented && !(event.target as Element).closest?.(TAKES_LETTERS) && !document.querySelector('dialog[open]')
    const pressed = (event: KeyboardEvent) => {
      const isLetter = event.key.length === 1 && event.key !== ' ' // a space presses buttons and scrolls
      if (isLetter && !event.metaKey && !event.ctrlKey && !event.altKey && !isComposing(event) && isStray(event)) composer.focus()
    }
    const pasted = (event: ClipboardEvent) => {
      if (!event.clipboardData || !isStray(event)) return
      event.preventDefault()
      composer.focus()
      if (!takeIn(event.clipboardData, composer)) composer.write(event.clipboardData.getData('text/plain'))
    }
    window.addEventListener('keydown', pressed)
    window.addEventListener('paste', pasted)
    return () => {
      window.removeEventListener('keydown', pressed)
      window.removeEventListener('paste', pasted)
    }
  }, [composer])
}
