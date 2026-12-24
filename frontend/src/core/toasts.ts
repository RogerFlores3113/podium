import { createStore } from './store'

export interface Toast {
  id: number
  text: string
  bad: boolean
  action?: { name: string; run(): void }
  /** Called once when it leaves without its action being used. */
  onEnd?(): void
}

export const toasts = createStore<Toast[]>([])
const AT_ONCE = 3
let last = 0

/** A short message in the corner. It goes away by itself. */
export function toast(text: string, more: Partial<Pick<Toast, 'bad' | 'action' | 'onEnd'>> = {}): number {
  const id = ++last
  toasts.set(now => [...now, { id, text, bad: false, ...more }])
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
