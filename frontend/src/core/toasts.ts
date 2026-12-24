import { createOwn } from './me'

export interface Toast {
  id: number
  text: string
  bad: boolean
  action?: { name: string; run(): void }
  /** It stays until somebody closes it, or `dismiss` does. */
  stays?: boolean
  /** Called once when it leaves without its action being used. */
  onEnd?(): void
}

export const toasts = createOwn<Toast[]>([])
const AT_ONCE = 3
let last = 0

/** A short message in the corner. It goes away by itself. Somebody who tries again and again reads it once. */
export function toast(text: string, more: Partial<Omit<Toast, 'id' | 'text'>> = {}): number {
  const id = ++last
  const others = toasts.get().filter(item => item.text !== text || item.action || item.onEnd)
  toasts.set([...others, { id, text, bad: false, ...more }])
  for (const old of toasts.get().slice(0, -AT_ONCE)) dismiss(old.id)
  return id
}

export function dismiss(id: number, used = false): void {
  const gone = toasts.get().find(item => item.id === id)
  if (!gone) return
  toasts.set(now => now.filter(item => item.id !== id))
  if (used) gone.action?.run()
  else gone.onEnd?.()
}

/** The window closes: whatever waited for a message to end happens now. */
export function endToasts(): void {
  for (const { id } of toasts.get()) dismiss(id)
}
