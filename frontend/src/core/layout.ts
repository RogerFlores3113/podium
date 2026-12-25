import { useSyncExternalStore } from 'react'
import { flushSync } from 'react-dom'
import { createOwn } from './me'
import { subscribe } from './router'
import { createKept } from './store'

/** Wide windows show the sidebar beside the page, narrow ones above it. */
export const NARROW = '(max-width: 760px)'

export const isNarrow = (): boolean => matchMedia(NARROW).matches

/** A finger, not a mouse. There a field that has the focus opens the keyboard. */
export const isTouch = (): boolean => matchMedia('(pointer: coarse)').matches

export const useNarrow = (): boolean => useSyncExternalStore(onWidth, isNarrow)

function onWidth(listener: () => void): () => void {
  const media = matchMedia(NARROW)
  media.addEventListener('change', listener)
  return () => media.removeEventListener('change', listener)
}

/** Whether the sidebar is there in a wide window. */
export const sidebar = createKept('sidebar', true)
/** Whether it lies above the page in a narrow one. Out of the way as soon as another page opens. */
export const drawer = createOwn(false)
subscribe(() => drawer.set(false))

export function toggleSidebar(): void {
  const which = isNarrow() ? drawer : sidebar
  which.set(now => !now)
}

export interface PanelContent {
  /** Which view of the `panel` slot. */
  id: string
  value: unknown
}
/** What stands beside the chat. */
export const panel = createOwn<PanelContent | null>(null)
export const panelWidth = createKept('panel.width', 480)
let opener: Element | null = null

export function openPanel(id: string, value: unknown): void {
  if (!panel.get()) opener = document.activeElement
  panel.set({ id, value })
}

/** Where the keyboard goes on once the panel is closed: to what opened it, if that is still there. */
export function leavePanel(): void {
  if (opener instanceof HTMLElement && opener.isConnected) opener.focus()
}

export function closePanel(): void {
  panel.set(null)
}

/** For what goes on in the message box, which the panel covers in a narrow window. At once, or the box could not have the focus. */
export function makeRoom(): void {
  if (isNarrow()) flushSync(closePanel)
}
