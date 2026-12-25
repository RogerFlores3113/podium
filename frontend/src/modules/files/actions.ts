import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import type { FileChanges, FileOut } from '../../api/schema'
import { fileAddress } from '../../chat/files'
import { closePanel, panel } from '../../core/layout'
import { takeAway } from '../../core/leaving'
import { slot } from '../../core/registry'
import { toast } from '../../core/toasts'
import { askFor } from '../../ui/dialog'
import type { MenuItem } from '../../ui/menu'
import { save } from '../../ui/save'
import { endingOf } from './kinds'

/** False when it did not work. The person has been told then. */
export async function changeFile(id: string, changes: FileChanges): Promise<boolean> {
  try {
    await call('PATCH /files/{file_id}', { file_id: id, body: changes })
    changed('/files', '/projects')
    return true
  } catch (error) {
    toast(sentence(error), { bad: true })
    return false
  }
}

async function rename(file: FileOut): Promise<void> {
  const given = await askFor({ title: 'Rename file', label: 'Name', value: file.name, action: 'Save' })
  if (!given) return
  const ending = /\.\w{1,8}$/.exec(file.name)?.[0] ?? ''
  const name = endingOf(given) ? given : given + ending // other programs go by the ending
  if (name !== file.name) await changeFile(file.id, { name })
}

async function keepForEveryChat(file: FileOut): Promise<void> {
  if (await changeFile(file.id, { project_id: null })) toast('It is in Files now, for every chat.')
}

export const download = ({ id, name }: FileOut): void => save(name, fileAddress(id))

function remove(file: FileOut): void {
  if (panel.get()?.value === file.id) closePanel()
  takeAway({
    ids: [file.id],
    words: `${file.name} deleted.`,
    async remove() {
      await call('DELETE /files/{file_id}', { file_id: file.id })
      changed('/files', '/projects')
    },
  })
}

export function itemsFor(file: FileOut): MenuItem[] {
  return [
    { name: 'Download', run: () => download(file) },
    { name: 'Rename', run: () => void rename(file) },
    ...(file.chat_id || file.project_id ? [{ name: 'Move to Files, for every chat', run: () => void keepForEveryChat(file) }] : []),
    ...slot('fileAction').map(({ name, run }) => ({ name, run: () => run(file) })),
    'line',
    { name: 'Delete', danger: true, run: () => remove(file) },
  ]
}
