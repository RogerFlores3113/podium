import { useSyncExternalStore } from 'react'
import { createOwn } from './me'
import { subscribe } from './router'
import { createKept } from './store'

/** Wide windows show the sidebar beside the page, narrow ones above it. */
export const NARROW = '(max-width: 760px)'

export const isNarrow = (): boolean => matchMedia(NARROW).matches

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

export function openPanel(id: string, value: unknown): void {
  panel.set({ id, value })
}

export function closePanel(): void {
  panel.set(null)
}
