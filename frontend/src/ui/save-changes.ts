// For forms that are saved with a button.
import { useEffect, useRef, type RefObject } from 'react'
import { isComposing } from '../core/keys'
import { confirm } from './dialog'

/** Only what is different now. What another window saved in the other fields stays that way. */
export function changesIn<T extends object>(before: T, now: T): Partial<T> {
  return Object.fromEntries(Object.entries(now).filter(([name, value]) => value !== before[name as keyof T])) as Partial<T>
}

/** Keys that mean something to a whole form, whichever of its fields has them. */
export function useFormKeys(form: RefObject<HTMLFormElement | null>, pressed: (event: KeyboardEvent) => void): void {
  useEffect(() => {
    const box = form.current
    const listen = (event: KeyboardEvent) => isComposing(event) || pressed(event)
    box?.addEventListener('keydown', listen)
    return () => box?.removeEventListener('keydown', listen)
  })
}

/** The way out of a form. When something in it would be lost, the person is asked first. */
export function useWayOut(isChanged: boolean, close: () => void) {
  const form = useRef<HTMLFormElement>(null)
  const leave = async () => {
    const question = { title: 'Close without saving?', text: 'What you have written here will be gone.', action: 'Close without saving', danger: true }
    if (!isChanged || (await confirm(question))) close()
  }
  // Browsers close a dialog on the second Esc whatever the page says, so the key must not reach them.
  useFormKeys(form, event => {
    if (event.key !== 'Escape') return
    event.preventDefault()
    void leave()
  })
  return { form, leave: () => void leave() }
}
