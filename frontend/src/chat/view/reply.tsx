import { memo, useMemo } from 'react'
import type { Message } from '../../api/types'
import type { OpenChat } from '../../core/module'
import { useStore } from '../../core/store'
import { Problem } from '../../ui/page'
import { groupsOf } from '../steps'
import { Actions } from './actions'
import { PartView } from './parts'
import { Elapsed, Steps } from './steps'

/** With `compared`, other replies to the same question stand beside it, so no arrows lead to them. */
export const Reply = memo(function Reply({ chat, id, compared }: { chat: OpenChat; id: string; compared?: boolean }) {
  const message = useStore(chat.state, now => now.messages.get(id))
  const parts = message?.parts
  const groups = useMemo(() => groupsOf(parts ?? []), [parts])
  if (!message) return null
  const isLive = message.status === 'running'
  const began = Date.parse(message.created_at)
  return (
    <article className={isLive ? 'message reply live' : 'message reply'} data-id={id} aria-busy={isLive}>
      <h2 className="unseen">{message.model?.name || 'Reply'}</h2>
      {groups.map((group, index) => {
        const isLast = isLive && index === groups.length - 1
        if ('part' in group) return <PartView key={group.at} part={group.part} message={message} isLive={isLast} />
        return <Steps key={group.at} steps={group.steps} isLive={isLast} since={index ? timeOf(message, group.at) : began} />
      })}
      {isLive && !groups.length && <Waits message={message} since={began} />}
      <Ending chat={chat} message={message} />
      {!isLive && <Actions chat={chat} message={message} on="reply" compared={compared} />}
    </article>
  )
})

/** Later steps are counted from when this window first saw them. */
const firstSeen = new Map<string, number>()
function timeOf(message: Message, at: number): number {
  const key = `${message.id}/${at}`
  const known = firstSeen.get(key) ?? Date.now()
  firstSeen.set(key, known)
  return known
}

/** Nothing has arrived yet. A model on this computer may have to be loaded first. */
function Waits({ message, since }: { message: Message; since: number }) {
  return (
    <div className="fold waits">
      <span className="pulse" />
      <span className="fold-title">{message.model?.name}</span>
      <Elapsed since={since} />
    </div>
  )
}

/** Why a reply ends before its end. */
function Ending({ chat, message }: { chat: OpenChat; message: Message }) {
  if (message.status === 'stopped') return <p className="notice">Stopped.</p>
  if (message.status === 'interrupted') return <Problem error="Podium was closed while this was written." again={() => chat.again(message.id)} />
  if (message.status !== 'error') return null
  const { message: text = 'This reply failed.', detail = '' } = message.error ?? {}
  return (
    <Problem error={text} again={() => chat.again(message.id)}>
      {detail && detail !== text && <details className="detail">
        <summary>What the provider said</summary>
        <pre>{detail}</pre>
      </details>}
    </Problem>
  )
}
