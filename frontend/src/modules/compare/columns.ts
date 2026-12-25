import type { Message } from '../../api/types'
import type { Messages } from '../../chat/tree'

const isSameModel = ({ model: a }: Message, { model: b }: Message) => a?.connection_id === b?.connection_id && a?.id === b?.id && a?.effort === b?.effort

/** One reply for every model that was asked at the same moment. A model that tried again is there with its newest one. */
export function columnsOf(messages: Messages, replies: readonly string[]): string[] {
  const all = replies.map(id => messages.get(id)).filter(message => message !== undefined)
  const first = all.find(one => all.some(other => other !== one && other.created_at === one.created_at))
  if (!first) return []
  const together = all.filter(one => one.created_at === first.created_at)
  return [...new Set(together.map(one => all.findLast(other => isSameModel(other, one))!.id))]
}
