// Exports on their way in. They go on when the page is left.
import { ApiError, call, sentence, upload } from '../../api/client'
import { changed, setData } from '../../api/data'
import type { ImportOut } from '../../api/schema'
import { many } from '../../core/format'
import { createOwn, me } from '../../core/me'
import { toast } from '../../core/toasts'

const LOOK_MS = 1000

/** The file that is being sent. One at a time, because Podium reads one at a time. */
export interface Sending {
  name: string
  progress: number // from 0 to 1
  /** Why Podium did not take it. */
  problem: string
  stop(): void
}
export const sending = createOwn<Sending | null>(null)

export async function bringIn(file: File): Promise<void> {
  const line = new AbortController()
  const stop = () => {
    line.abort()
    sending.set(null)
  }
  const change = (changes: Partial<Sending>) => sending.set(now => now && { ...now, ...changes })
  sending.set({ name: file.name, progress: 0, problem: '', stop })
  const form = new FormData()
  form.append('file', file)
  try {
    const begun = await upload('POST /imports', form, { signal: line.signal, onProgress: progress => change({ progress }) })
    sending.set(null)
    changed('/imports')
    void follow(begun.id)
  } catch (error) {
    if (!line.signal.aborted) change({ problem: sentence(error) })
  }
}

const followed = new Set<string>()

/** Looks again and again until an import is over, and then tells everybody. */
export async function follow(id: string): Promise<void> {
  if (followed.has(id)) return
  followed.add(id)
  try {
    while (me.get()) {
      await new Promise(resolve => setTimeout(resolve, LOOK_MS))
      const now = await look(id)
      if (now === 'gone') return
      if (!now) continue
      setData('GET /imports', {}, all => all.map(one => (one.id === id ? now : one)))
      if (now.state !== 'working') return tell(now)
    }
  } finally {
    followed.delete(id)
  }
}

async function look(id: string): Promise<ImportOut | 'gone' | null> {
  try {
    return await call('GET /imports/{import_id}', { import_id: id })
  } catch (error) {
    return error instanceof ApiError && error.status === 404 ? 'gone' : null // otherwise Podium may be back in a moment
  }
}

function tell(done: ImportOut): void {
  changed('/imports', '/chats', '/projects', '/files', '/prompts', '/skills', '/memories')
  if (location.pathname === '/settings/data') return // it stands there already
  if (done.error) toast(done.error, { bad: true })
  else toast(`Import done: ${many(done.chats, 'chat')}.`)
}
