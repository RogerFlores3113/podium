import { lazily } from '../../core/lazily'
import { createOwn } from '../../core/me'
import type { Composer } from '../../core/module'
import { useStore } from '../../core/store'

/** The message box that wants a file which Podium has already. */
export const lookingFor = createOwn<Composer | null>(null)

const EarlierFiles = lazily(() => import('./earlier').then(module => module.EarlierFiles))

export function Earlier() {
  const composer = useStore(lookingFor)
  return composer && <EarlierFiles composer={composer} onClose={() => lookingFor.set(null)} />
}
