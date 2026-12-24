import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import type { ChatChanges } from '../../api/schema'
import type { Chat, Message } from '../../api/types'
import { addressOf, current, forgetChats, freshChat, openChat } from '../../chat/open'
import { textOf } from '../../chat/view/question'
import type { UserPart } from '../../api/types'
import { many } from '../../core/format'
import { takeAway } from '../../core/leaving'
import type { OpenChat } from '../../core/module'
import { navigate } from '../../core/router'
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
    for (const { id } of chats) openChat(id)?.refresh()
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/chats')
}

/** They can be brought back for a moment. */
export function remove(chats: Chat[]): void {
  const ids = chats.map(({ id }) => id)
  leaveIfOpen(chats, true)
  takeAway({
    ids,
    words: `${many(chats.length, 'chat')} deleted.`,
    async remove() {
      await call('POST /chats/delete', { body: { ids } })
      forgetChats(ids)
      changed('/chats')
    },
  })
}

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
