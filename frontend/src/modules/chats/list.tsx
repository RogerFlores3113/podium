import { useMemo } from 'react'
import { useData } from '../../api/data'
import type { Chat } from '../../api/types'
import { dayGroup } from '../../core/format'
import { useStaying } from '../../core/leaving'
import { Link } from '../../core/router'
import { Problem } from '../../ui/page'
import { ChatRow } from './row'

/** The chats in the sidebar: pinned ones, then by day. */
export function ChatList() {
  const { data, error, again } = useData('GET /chats')
  const pinned = useStaying(data?.pinned)
  const chats = useStaying(data?.chats)
  const groups = useMemo(() => {
    const made: [name: string, chats: Chat[]][] = []
    if (pinned?.length) made.push(['Pinned', pinned])
    for (const chat of chats ?? []) {
      const name = dayGroup(chat.updated_at)
      if (made.at(-1)?.[0] === name) made.at(-1)![1].push(chat)
      else made.push([name, [chat]])
    }
    return made
  }, [pinned, chats])
  if (error && !data) return <Problem error={error} again={again} />
  return (
    <>
      {groups.map(([name, some]) => (
        <section key={name} aria-label={name}>
          <h2 className="side-title">{name}</h2>
          {some.map(chat => (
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
