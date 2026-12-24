import { call, sentence } from '../../api/client'
import { filePiece } from '../../chat/message-box'
import { newId } from '../../core/ids'
import type { Composer } from '../../core/module'
import { partOf } from './kinds'
import { send } from './send'

const LOOK_MS = 1000

/** Puts files into the message that is being written, at once, and sends them to Podium meanwhile. Gives back the ids of the pieces. */
export function attach(files: File[], composer: Composer): string[] {
  return files.map(file => {
    const id = newId()
    void bring(id, file, composer)
    return id
  })
}

async function bring(id: string, file: File, composer: Composer): Promise<void> {
  const picture = file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined
  const isThere = () => composer.state.get().pieces.some(piece => piece.id === id)
  composer.add({ id, name: file.name, part: null, progress: 0, picture })
  const stop = new AbortController()
  const letGo = composer.state.subscribe(() => !isThere() && stop.abort())
  try {
    const sent = await send(file, { chat_id: composer.chat.id }, stop.signal, progress => composer.update(id, { progress }))
    composer.update(id, { ...filePiece(partOf(sent)), id, progress: undefined })
    let now = sent
    while (now.status === 'processing' && isThere()) {
      await new Promise(resolve => setTimeout(resolve, LOOK_MS))
      now = await call('GET /files/{file_id}', { file_id: sent.id, signal: stop.signal })
    }
    if (now.status === 'error') composer.update(id, { problem: now.error ?? 'Podium could not read this file.' })
  } catch (error) {
    if (isThere()) composer.update(id, { problem: sentence(error), progress: undefined, picture: undefined })
  } finally {
    letGo()
    if (picture) URL.revokeObjectURL(picture)
  }
}
