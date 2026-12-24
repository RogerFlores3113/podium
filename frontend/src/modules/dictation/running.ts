import { sentence } from '../../api/client'
import type { Connection, ModelRef } from '../../api/types'
import type { Composer } from '../../core/module'
import { createOwn } from '../../core/me'
import { toast } from '../../core/toasts'
import type { Dictation } from './dictation'

/** What is being dictated, by the message box that the words go into. */
export const running = createOwn<ReadonlyMap<Composer, Dictation>>(new Map())
/** The message box that got the last words. */
export const written = createOwn<Composer | null>(null)

/** There has to be a model that listens, and its provider has to be there and switched on. */
export function canDictate(model: ModelRef | null | undefined, connections: Connection[] | undefined): boolean {
  if (!model) return false
  return !connections || connections.some(({ id, enabled }) => id === model.connection_id && enabled)
}

/** Begins to listen. The second time it ends, and the words are written down. */
export async function dictate(composer: Composer): Promise<void> {
  const now = running.get().get(composer)
  if (now) return now.goOn()
  try {
    const { begin } = await import('./dictation')
    begin(composer)
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}
