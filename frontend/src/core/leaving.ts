// Things that were deleted and can still be brought back.
import { useMemo } from 'react'
import { sentence } from '../api/client'
import { createOwn } from './me'
import { useStore } from './store'
import { toast } from './toasts'

/** No list shows them. */
export const leaving = createOwn<ReadonlySet<string>>(new Set())

/** Gone from every list at once, and from the server when nobody has pressed Undo. */
export function takeAway({ ids, words, remove }: { ids: string[]; words: string; remove(): Promise<unknown> }): void {
  leaving.set(now => new Set([...now, ...ids]))
  const comeBack = () => leaving.set(now => new Set([...now].filter(id => !ids.includes(id))))
  toast(words, {
    action: { name: 'Undo', run: comeBack },
    async onEnd() {
      try {
        await remove()
      } catch (error) {
        comeBack()
        toast(sentence(error), { bad: true })
      }
    },
  })
}

/** Those that are still there. */
export function useStaying<T extends { id: string }>(items: T[] | undefined): T[] | undefined {
  const gone = useStore(leaving)
  return useMemo(() => items?.filter(({ id }) => !gone.has(id)), [items, gone])
}
