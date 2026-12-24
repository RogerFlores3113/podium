import { call, sentence } from '../../api/client'
import type { FileOut } from '../../api/schema'
import { dropFiles, fileAddress } from '../../chat/files'
import { filePiece } from '../../chat/message-box'
import { newId } from '../../core/ids'
import type { Composer } from '../../core/module'
import { partOf } from './kinds'
import { send } from './send'

const LOOK_MS = 1000

/** Puts files into the message that is being written, at once, and sends them to Podium meanwhile. Gives back the ids of the pieces. */
export function attach(files: File[], composer: Composer): string[] {
  return files.map(file => {
    const picture = file.type.startsWith('image/') ? URL.createObjectURL(file) : undefined
    return bring(file.name, picture, composer, (signal, onProgress) => send(file, { chat_id: composer.chat.id }, signal, onProgress))
  })
}

/** The same for a file that Podium has already, in whatever place. */
export function attachAgain({ id, name, kind }: FileOut, composer: Composer): string {
  const picture = kind === 'image' ? fileAddress(id) : undefined
  return bring(name, picture, composer, () => call('POST /files/{file_id}/use', { file_id: id, body: { chat_id: composer.chat.id } }))
}

type Way = (signal: AbortSignal, onProgress: (part: number) => void) => Promise<FileOut>

function bring(name: string, picture: string | undefined, composer: Composer, way: Way): string {
  const id = newId()
  composer.add({ id, name, part: null, progress: 0, picture })
  void follow(id, composer, way).finally(() => picture && URL.revokeObjectURL(picture))
  return id
}

async function follow(id: string, composer: Composer, way: Way): Promise<void> {
  const pieces = () => composer.state.get().pieces
  const isThere = () => pieces().some(piece => piece.id === id)
  const stop = new AbortController()
  const letGo = composer.state.subscribe(() => !isThere() && stop.abort())
  try {
    const sent = await way(stop.signal, progress => composer.update(id, { progress }))
    if (!isThere()) return dropFiles([partOf(sent)])
    // Without its part it can go, and the file stays for the piece that has it.
    if (pieces().some(({ part }) => part?.type === 'file' && part.file_id === sent.id)) return composer.remove(id)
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
  }
}
