// What is pasted or dropped, and what of it becomes a file.
import type { Composer } from '../../core/module'
import { toast } from '../../core/toasts'
import { attach } from './attach'

const LONG_TEXT = 10_000

/** The files in something pasted or dropped. Folders are left out, and the person is told. */
export function filesIn(data: DataTransfer): File[] {
  const items = [...data.items].filter(item => item.kind === 'file')
  const files = items.filter(item => !item.webkitGetAsEntry?.()?.isDirectory).map(item => item.getAsFile())
  if (files.length < items.length) toast('A folder cannot be added. Open it and choose the files in it.', { bad: true })
  return files.filter(file => file !== null)
}

export function takeFiles(data: DataTransfer, composer: Composer): boolean {
  // Word and Excel put a picture of the text next to the text. The text is what is meant.
  if (data.types.includes('text/plain') && data.types.includes('text/html')) return false
  const hasFiles = [...data.items].some(item => item.kind === 'file')
  if (hasFiles) attach(filesIn(data), composer)
  return hasFiles
}

/** A long text would push everything else out of the box. */
export function takeLongText(data: DataTransfer, composer: Composer): boolean {
  const text = data.getData('text/plain')
  if (text.length <= LONG_TEXT) return false
  const [id] = attach([new File([text], 'Pasted text.txt', { type: 'text/plain' })], composer)
  const putBack = () => {
    composer.remove(id!)
    composer.write(text)
  }
  toast('This text is long, so it goes along as a file.', { action: { name: 'Put it in the message', run: putBack } })
  return true
}
