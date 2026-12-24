import { call, sentence } from '../../api/client'
import { changed, setData } from '../../api/data'
import type { ChatChanges } from '../../api/schema'
import type { Chat, Message } from '../../api/types'
import { addressOf, current, freshChat, openChat } from '../../chat/open'
import { textOf } from '../../chat/view/question'
import type { UserPart } from '../../api/types'
import { many } from '../../core/format'
import type { OpenChat } from '../../core/module'
import { navigate } from '../../core/router'
import { createStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { copyText } from '../../ui/copy'
import { askFor } from '../../ui/dialog'

export const titleOf = (chat: Pick<Chat, 'title'>): string => chat.title || 'New chat'

/** An empty chat. When one is there already, only the cursor goes back to it. */
export function startNew({ temporary = false } = {}): void {
  const chat = freshChat()
  void chat.change({ temporary })
  navigate('/')
  chat.composer.focus()
}

export async function changeChat(chat: Chat, changes: ChatChanges): Promise<void> {
  const open = openChat(chat.id)
  if (open?.state.get().chat) return open.change(changes)
  try {
    await call('PATCH /chats/{chat_id}', { chat_id: chat.id, body: changes })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/chats')
}

export async function rename(chat: Chat): Promise<void> {
  const title = await askFor({ title: 'Rename chat', label: 'Name', value: titleOf(chat), action: 'Save' })
  if (title && title !== chat.title) await changeChat(chat, { title })
}

export async function archive(chats: Chat[], archived: boolean): Promise<void> {
  leaveIfOpen(chats, archived)
  await changeMany(chats, archived)
  const words = `${many(chats.length, 'chat')} ${archived ? 'archived' : 'moved back'}.`
  toast(words, { action: { name: 'Undo', run: () => void changeMany(chats, !archived) } })
}

async function changeMany(chats: Chat[], archived: boolean): Promise<void> {
  try {
    await call('POST /chats/change', { body: { ids: chats.map(({ id }) => id), archived } })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/chats')
}

/** Deleted chats that can still be brought back. No list shows them. */
export const leaving = createStore<ReadonlySet<string>>(new Set())

/** They are gone from every list at once, and from the server when nobody has pressed Undo. */
export function remove(chats: Chat[]): void {
  const ids = chats.map(({ id }) => id)
  leaving.set(now => new Set([...now, ...ids]))
  leaveIfOpen(chats, true)
  const comeBack = () => leaving.set(now => new Set([...now].filter(id => !ids.includes(id))))
  toast(`${many(chats.length, 'chat')} deleted.`, {
    action: { name: 'Undo', run: comeBack },
    async onEnd() {
      try {
        await call('POST /chats/delete', { body: { ids } })
        setData('GET /chats', undefined, now => ({ ...now, pinned: without(now.pinned, ids), chats: without(now.chats, ids) }))
        changed('/chats')
      } catch (error) {
        comeBack()
        toast(sentence(error), { bad: true })
      }
    },
  })
}

const without = (chats: Chat[], ids: string[]) => chats.filter(({ id }) => !ids.includes(id))

function leaveIfOpen(chats: Chat[], isLeaving: boolean): void {
  if (isLeaving && chats.some(({ id }) => id === current.get()?.id)) navigate('/')
}

/** The same chat up to this message, as a new one. */
export async function branch(message: Message, chat: OpenChat): Promise<void> {
  try {
    const { id } = await call('POST /chats/{chat_id}/copy', { chat_id: chat.id, body: { message_id: message.id } })
    changed('/chats')
    navigate(addressOf(id))
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}

export const copyMessage = (message: Message): Promise<boolean> => copyText(textOf(message.parts as UserPart[]))

/** The newest reply of the chat on the page. */
export async function copyLast(): Promise<void> {
  const now = current.get()?.state.get()
  for (let id = now?.leaf ?? null; id; ) {
    const message = now!.messages.get(id)!
    if (message.role === 'assistant') {
      if (await copyMessage(message)) toast('Reply copied.')
      return
    }
    id = message.parent_id
  }
}
