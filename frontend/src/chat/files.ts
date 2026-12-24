// Files in messages: where they are, how they are opened, and what becomes of those that are not sent.
import { API, call } from '../api/client'
import type { UserPart } from '../api/types'
import { openPanel } from '../core/layout'
import { me } from '../core/me'
import { slot } from '../core/registry'

/** Where the browser can load a file from. */
export const fileAddress = (id: string): string => `${API}/files/${id}/content?key=${me.get()?.files_key ?? ''}`

/** Beside the page, or in a window of its own while nothing here can show files. */
export function openFile(id: string): void {
  if (slot('panel').some(panel => panel.id === 'file')) openPanel('file', id)
  else window.open(fileAddress(id), '_blank', 'noopener')
}

/** The person took them out before the message went. The server keeps what a message shows, and what is in the library. */
export function dropFiles(parts: (UserPart | null)[]): void {
  for (const part of parts) {
    // When this fails, the file goes together with its chat.
    if (part?.type === 'file') void call('DELETE /files/{file_id}', { file_id: part.file_id, unsent: true }).catch(() => {})
  }
}
