import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import type { ChatChanges } from '../../api/schema'
import type { Chat, Message } from '../../api/types'
import { addressOf, current, forgetChats, freshChat, openChat } from '../../chat/open'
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
  if (!title || title === chat.title) return
  await changeChat(chat, { title })
  changed('/files') // which say what chat they are from
}

export async function archive(chats: Chat[], archived: boolean): Promise<void> {
  if (!(await changeMany(chats, archived))) return
  leaveIfOpen(chats, archived)
  const words = `${many(chats.length, 'chat')} ${archived ? 'archived' : 'moved back'}.`
  toast(words, { action: { name: 'Undo', run: () => void changeMany(chats, !archived) } })
}

/** True when it worked. */
async function changeMany(chats: Chat[], archived: boolean): Promise<boolean> {
  try {
    await call('POST /chats/change', { body: { ids: chats.map(({ id }) => id), archived } })
  } catch (error) {
    toast(sentence(error), { bad: true })
    return false
  } finally {
    changed('/chats')
  }
  for (const { id } of chats) openChat(id)?.refresh()
  return true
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
      changed('/chats', '/files') // theirs are gone too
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

/** Texts with something between them, such as a tool, are paragraphs of their own on the page too. */
export function copyMessage({ parts }: Message): Promise<boolean> {
  return copyText(parts.flatMap(part => (part.type === 'text' && part.text.trim() ? [part.text.trim()] : [])).join('\n\n'))
}

/** The newest reply of the chat on the page. */
function lastReply(): Message | undefined {
  const now = current.get()?.state.get()
  for (let id = now?.leaf ?? null; id; ) {
    const message: Message = now!.messages.get(id)!
    if (message.role === 'assistant') return message
    id = message.parent_id
  }
}

export async function copyLast(): Promise<void> {
  const reply = lastReply()
  if (reply && (await copyMessage(reply))) toast('Reply copied.')
}

/** Imported chats can begin with a reply, or have two in a row. Only a question can be answered again. */
export const isAnswer = ({ parent_id }: Message, chat: OpenChat): boolean => chat.state.get().messages.get(parent_id ?? '')?.role === 'user'

export function canTryAgain(): boolean {
  const chat = current.get()
  const reply = lastReply()
  return Boolean(reply && !chat!.state.get().run && isAnswer(reply, chat!))
}

export const tryAgain = (): void => current.get()!.again(lastReply()!.id)
