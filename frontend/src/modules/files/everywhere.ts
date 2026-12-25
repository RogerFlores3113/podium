// Files of all chats, of all projects and of the library, found by their names.
import { useMemo, useState } from 'react'
import { useData } from '../../api/data'
import type { FileFound } from '../../api/schema'
import { useStaying } from '../../core/leaving'
import { isCalled } from './kinds'

const PAGE = 50
const MOST = 1000 // the server gives no more at once
const LONGEST = 200 // letters. No name has more, and the server takes no more

/** The newest ones with this in their names. Until the server has answered, those that fit among what it gave last. */
export function useFiles(text: string, inChats: boolean) {
  const [limit, setLimit] = useState(PAGE)
  const { data, error, again } = useData('GET /files/all', { text: text.trim().slice(0, LONGEST), in_chats: inChats, limit })
  const [last, setLast] = useState(data)
  if (data && data !== last) setLast(data)
  // What it answers to this text is right as it is. It knows more about letters.
  const files = useStaying(useMemo(() => data?.files ?? last?.files.filter(file => isCalled(file, text)), [data, last, text]))
  const isLooking = !data && !error
  return {
    files,
    isLooking,
    hasMore: (data ?? last)?.more ?? false,
    /** Null when only a search leads to the others. */
    more: limit < MOST ? () => isLooking || setLimit(limit + PAGE) : null,
    /** Why there is no answer. */
    error: data ? null : error,
    again,
  }
}

/** What the place of a file is called. */
export const placeOf = ({ chat_id, place }: FileFound): string => place || (chat_id ? 'New chat' : 'Files')
