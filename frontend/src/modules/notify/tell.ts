import { knownData } from '../../api/data'
import type { Message } from '../../api/types'
import { addressOf, answering, onAnswered, openChat, unseen } from '../../chat/open'
import { isAnotherInFront, isInFront } from '../../core/front'
import { many } from '../../core/format'
import { navigate } from '../../core/router'
import { createKept } from '../../core/store'
import { plainBlocks } from '../../markdown/plain'

export type When = 'never' | 'away' | 'always'
/** Kept in this browser and not with the account, because every browser gives its own permission. */
export const when = createKept<When>('notify', 'never')

const LONGEST = 160

/** From now on, until the returned function is called. */
export function startTelling(): () => void {
  let before = answering.get()
  const stop = [
    onAnswered((chat, replies) => void tell(chat, textOf(replies))),
    answering.subscribe(() => {
      const now = answering.get()
      for (const [chat, asks] of now) if (asks && !before.get(chat)) void tell(chat, 'A tool asks to run.')
      before = now
    }),
    unseen.subscribe(showCount),
  ]
  showCount()
  return () => {
    stop.forEach(end => end())
    mark(0)
  }
}

export async function tell(chat: string, text: string): Promise<void> {
  if (!(await isWanted(chat))) return
  const title = openChat(chat)?.state.get().chat?.title || listedTitle(chat) || 'Podium'
  try {
    // The same tag from several windows gives one message, not several.
    const message = new Notification(title, { body: text, tag: chat, icon: '/icon-192.png' })
    message.addEventListener('click', () => {
      window.focus()
      navigate(addressOf(chat))
      message.close()
    })
  } catch {} // phones show messages only from a service worker
}

/** Nobody has to be told about what they are looking at. With another window in front, that one takes care of it. */
async function isWanted(chat: string): Promise<boolean> {
  if (when.get() === 'never' || Notification.permission !== 'granted') return false
  if (isInFront()) return when.get() === 'always' && !openChat(chat)?.isShown
  return !(await isAnotherInFront())
}

function listedTitle(id: string): string | null | undefined {
  const { pinned = [], chats = [] } = knownData('GET /chats') ?? {}
  return [...pinned, ...chats].find(chat => chat.id === id)?.title
}

function textOf(replies: Message[] | null): string {
  if (!replies) return 'The reply is there.'
  if (replies.length > 1) return `${many(replies.length, 'reply', 'replies')} are there.`
  const [{ status, error, parts }] = replies as [Message]
  if (status === 'error') return error?.message ?? 'The reply failed.'
  const text = parts.flatMap(part => (part.type === 'text' ? plainBlocks(part.text) : [])).join(' ')
  return text.length > LONGEST ? `${text.slice(0, LONGEST)}…` : text || 'The reply is there.'
}

/** On the icon of the installed app. */
const showCount = (): void => mark(unseen.get().length)

function mark(count: number): void {
  void (count ? navigator.setAppBadge?.(count) : navigator.clearAppBadge?.())?.catch(() => {})
}
