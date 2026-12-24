import { useMemo } from 'react'
import { useData } from '../../api/data'
import type { Chat } from '../../api/types'
import { dayGroup } from '../../core/format'
import { Link } from '../../core/router'
import { useStore } from '../../core/store'
import { Problem } from '../../ui/page'
import { leaving } from './actions'
import { ChatRow } from './row'

/** The chats in the sidebar: pinned ones, then by day. */
export function ChatList() {
  const { data, error, again } = useData('GET /chats')
  const gone = useStore(leaving)
  const groups = useMemo(() => {
    const here = (chats: Chat[] = []) => chats.filter(chat => !gone.has(chat.id))
    const made: [name: string, chats: Chat[]][] = []
    if (here(data?.pinned).length) made.push(['Pinned', here(data!.pinned)])
    for (const chat of here(data?.chats)) {
      const name = dayGroup(chat.updated_at)
      if (made.at(-1)?.[0] === name) made.at(-1)![1].push(chat)
      else made.push([name, [chat]])
    }
    return made
  }, [data, gone])
  if (error && !data) return <Problem error={error} again={again} />
  return (
    <>
      {groups.map(([name, chats]) => (
        <section key={name} aria-label={name}>
          <h2 className="side-title">{name}</h2>
          {chats.map(chat => (
            <ChatRow key={chat.id} chat={chat} />
          ))}
        </section>
      ))}
      {data && (data.more || groups.length > 0) && (
        <Link to="/chats" className="side-row quiet">
          <span className="cut">All chats</span>
        </Link>
      )}
    </>
  )
}
