// Files of all chats, of all projects and of the library, found by their names.
import { useMemo, useState } from 'react'
import { useData } from '../../api/data'
import type { FileFound } from '../../api/schema'
import { useStaying } from '../../core/leaving'
import { isCalled } from './kinds'

const PAGE = 50

/** The newest ones with this in their names. What was found before stays until there is something newer. */
export function useFiles(text: string, inChats: boolean) {
  const [limit, setLimit] = useState(PAGE)
  const { data, error, again } = useData('GET /files/all', { text: text.trim(), in_chats: inChats, limit })
  const [last, setLast] = useState(data)
  if (data && data !== last) setLast(data)
  const page = data ?? last
  const files = useStaying(useMemo(() => page?.files.filter(file => isCalled(file, text)), [page, text]))
  return { files, hasMore: page?.more ?? false, more: () => setLimit(limit + PAGE), error, again }
}

/** What the place of a file is called. */
export const placeOf = ({ chat_id, place }: FileFound): string => place || (chat_id ? 'New chat' : 'Files')
