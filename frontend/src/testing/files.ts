import type { UserEvent } from '@testing-library/user-event'
import type { FileFound, FileOut } from '../api/schema'

export function fileOut(more: Partial<FileOut> = {}): FileOut {
  return {
    id: 'f1',
    name: 'report.pdf',
    mime: 'application/pdf',
    kind: 'pdf',
    size: 340_000,
    status: 'ready',
    error: null,
    page_count: 12,
    tokens: 4000,
    chat_id: null,
    project_id: null,
    created_at: '2026-12-24T10:00:00Z',
    ...more,
  }
}

/** One of all files, in a chat unless something else is said. */
export function fileFound(more: Partial<FileFound> = {}): FileFound {
  return { ...fileOut(), chat_id: 'c1', place: 'Garden', ...more }
}

/** Answers the system's window for choosing files, which something has just opened. */
export async function chooseFiles(user: UserEvent, ...files: File[]): Promise<void> {
  await user.upload(document.querySelector<HTMLInputElement>('input[type=file]')!, files)
}

/** What a browser hands over when something is pasted or dropped. */
export function transfer({ files = [], folders = [], texts = {} }: { files?: File[]; folders?: string[]; texts?: Record<string, string> }): DataTransfer {
  const items = [
    ...Object.keys(texts).map(type => ({ kind: 'string', type, getAsFile: () => null })),
    ...files.map(file => ({ kind: 'file', type: file.type, getAsFile: () => file, webkitGetAsEntry: () => ({ isDirectory: false }) })),
    ...folders.map(name => ({ kind: 'file', type: '', getAsFile: () => new File([], name), webkitGetAsEntry: () => ({ isDirectory: true }) })),
  ]
  const types = [...Object.keys(texts), ...(files.length + folders.length ? ['Files'] : [])]
  return { items, files, types, getData: (type: string) => texts[type] ?? '' } as unknown as DataTransfer
}
