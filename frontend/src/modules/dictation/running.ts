import { sentence } from '../../api/client'
import type { Composer } from '../../core/module'
import { createOwn } from '../../core/me'
import { toast } from '../../core/toasts'
import type { Dictation } from './dictation'

/** What is being dictated, by the message box that the words go into. */
export const running = createOwn<ReadonlyMap<Composer, Dictation>>(new Map())

/** Begins to listen. The second time it ends, and the words are written down. */
export async function dictate(composer: Composer): Promise<void> {
  const now = running.get().get(composer)
  if (now) return now.finish()
  try {
    const { begin } = await import('./dictation')
    await begin(composer)
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}
