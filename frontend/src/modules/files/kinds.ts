import type { FileOut, FilePart } from '../../api/schema'
import { ago, bytes, many } from '../../core/format'

/** What stands after the last dot of a name, in small letters. */
export function endingOf(name: string): string {
  return /\.(\w{1,8})$/.exec(name)?.[1]?.toLowerCase() ?? ''
}

/** Whether this stands in the name of the file, in whatever letters. A Mac can write é as two signs, and names have it as one. */
export const isCalled = ({ name }: FileOut, text: string): boolean => name.toLowerCase().includes(text.trim().normalize('NFC').toLowerCase())

const KINDS: Record<FileOut['kind'], string> = { image: 'Picture', pdf: 'PDF', audio: 'Audio', text: 'Text', other: 'File' }

/** "PDF · 12 pages · 340 KB · yesterday" */
export function about({ name, kind, page_count, size, created_at }: FileOut): string {
  const type = endingOf(name).toUpperCase() || KINDS[kind]
  return [type, page_count && many(page_count, 'page'), bytes(size), ago(created_at)].filter(Boolean).join(' · ')
}

/** How a message refers to it. */
export function partOf({ id, name, mime, kind, size }: FileOut): FilePart {
  return { type: 'file', file_id: id, name, mime, kind, size }
}
