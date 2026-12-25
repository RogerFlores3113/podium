import { call, upload } from '../../api/client'
import type { FileOut } from '../../api/schema'
import { readyToSend } from './pictures'

/** Browsers open six connections to one server, and the chat needs some of them. */
const lanes: Promise<unknown>[] = [Promise.resolve(), Promise.resolve(), Promise.resolve()]
let next = 0

function inTurn<T>(work: () => Promise<T>): Promise<T> {
  const lane = next++ % lanes.length
  const done = lanes[lane]!.then(work)
  lanes[lane] = done.catch(() => {})
  return done
}

/** Null is the library. */
export type Place = { chat_id: string } | { project_id: string } | null

/** Send a file to Podium. When the signal comes too late to hold it back, it is deleted there again. */
export function send(file: File, place: Place, signal: AbortSignal, onProgress: (part: number) => void): Promise<FileOut> {
  return inTurn(async () => {
    signal.throwIfAborted()
    const form = new FormData()
    for (const [name, id] of Object.entries(place ?? {})) form.set(name, id)
    // What is kept stays as it is. What goes to a model gets a size that models can take.
    form.set('file', place && 'chat_id' in place ? await readyToSend(file) : file)
    let isOut = false
    const stop = new AbortController()
    const cancel = () => isOut || stop.abort(signal.reason)
    signal.addEventListener('abort', cancel)
    try {
      const sent = await upload('POST /files', form, {
        signal: stop.signal,
        onProgress(part) {
          isOut = part === 1
          onProgress(part)
        },
      })
      if (!signal.aborted) return sent
      await call('DELETE /files/{file_id}', { file_id: sent.id })
      throw signal.reason
    } finally {
      signal.removeEventListener('abort', cancel)
    }
  })
}
