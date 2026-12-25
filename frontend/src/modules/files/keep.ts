// Files for the library or a project, while they are on their way.
import { sentence } from '../../api/client'
import { changed } from '../../api/data'
import { newId } from '../../core/ids'
import { createOwn } from '../../core/me'
import { send } from './send'

export interface Arriving {
  id: string
  name: string
  /** Null for the library. */
  project: string | null
  progress: number
  problem?: string
  /** Not after all. Also takes away one that did not work. */
  stop(): void
}

export const arriving = createOwn<Arriving[]>([])

export function keep(files: File[], project: string | null): void {
  for (const file of files) void keepOne(file, project)
}

async function keepOne(file: File, project: string | null): Promise<void> {
  const id = newId()
  const aborter = new AbortController()
  const leave = () => arriving.set(now => now.filter(one => one.id !== id))
  const change = (changes: Partial<Arriving>) => arriving.set(now => now.map(one => (one.id === id ? { ...one, ...changes } : one)))
  const stop = () => {
    leave()
    aborter.abort()
  }
  arriving.set(now => [...now, { id, name: file.name, project, progress: 0, stop }])
  try {
    await send(file, project ? { project_id: project } : null, aborter.signal, progress => change({ progress }))
    leave()
  } catch (error) {
    change({ problem: sentence(error) })
  }
  changed('/files', '/projects')
}
