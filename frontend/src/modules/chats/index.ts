import './chats.css'
import { addressOf, current, keepWatch } from '../../chat/open'
import { onThisChat } from '../../chat/commands'
import { fileAddress } from '../../chat/files'
import { asking, Asking, decide } from '../../chat/view/asking'
import { Pieces } from '../../chat/view/composer'
import { parts } from '../../chat/view/parts'
import { WaitingList } from '../../chat/view/waiting'
import type { Message } from '../../api/types'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { copyPicture } from '../../ui/copy'
import { save } from '../../ui/save'
import { archive, branch, canTryAgain, changeChat, copyLast, copyMessage, isAnswer, remove, rename, startNew, tryAgain } from './actions'
import { Temporary } from './header'
import { ChatList } from './list'
import { ReplyNote } from './note'
import { ChatPage } from './page'

/** A tool asks, and nothing is typed that the keys could be meant for. */
const canDecide = () => {
  const chat = current.get()
  return Boolean(chat && asking(chat.state.get()) && chat.composer.state.get().blank)
}
/** One that failed has the same button next to the reason. */
const isWhole = ({ status }: Message) => status !== 'error' && status !== 'interrupted'
const isReplying = () => Boolean(current.get()?.state.get().run)

export const chatsModule: Module = {
  id: 'chats',
  name: 'Chats',
  about: 'Talking to models, and the list of everything that was said.',
  fixed: true,
  start: keepWatch,
  fills: {
    page: [
      { path: '/', view: ChatPage },
      { path: '/c/:id', view: ChatPage },
      { path: '/chats', view: lazily(() => import('./all').then(module => module.AllChats)) },
    ],
    sidebarRow: [{ id: 'new', name: 'New chat', command: 'newChat', order: 10 }],
    sidebarPart: [{ id: 'chats', view: ChatList, order: 50 }],
    command: [
      { id: 'newChat', name: 'New chat', keys: ['mod+shift+o'], run: startNew },
      { id: 'temporaryChat', name: 'New temporary chat', run: () => startNew({ temporary: true }) },
      { id: 'copyLast', name: 'Copy the last reply', when: () => current.get() !== null, run: copyLast },
      { id: 'tryAgain', name: 'Try the last reply again', when: canTryAgain, run: tryAgain },
      onThisChat('renameChat', 'Rename this chat', chat => void rename(chat)),
      onThisChat('pinChat', 'Pin or unpin this chat', chat => void changeChat(chat, { pinned: !chat.pinned_at })),
      onThisChat('archiveChat', 'Archive this chat', chat => void archive([chat], true), chat => !chat.archived_at),
      onThisChat('deleteChat', 'Delete this chat', chat => remove([chat])),
      { id: 'allowOnce', name: 'Allow a tool once', keys: 'mod+enter', hidden: true, when: canDecide, run: () => void decide(current.get()!, 'allow') },
      { id: 'decline', name: 'Decline a tool', keys: 'escape', hidden: true, when: canDecide, run: () => void decide(current.get()!, 'deny') },
      { id: 'stop', name: 'Stop the reply', keys: 'escape', when: isReplying, run: () => current.get()!.stop() },
      // The message box listens for this one itself. It is here to be listed, and to be changed.
      { id: 'sendNow', name: 'Stop the reply and send', keys: 'mod+enter', hidden: true, when: () => false, run: () => {} },
    ],
    chatHeader: [{ id: 'temporary', view: Temporary, order: 10 }],
    chatAction: [
      { id: 'rename', name: 'Rename', order: 10, run: ([chat]) => void rename(chat!) },
      { id: 'pin', name: ([chat]) => (chat!.pinned_at ? 'Unpin' : 'Pin'), order: 20, run: ([chat]) => void changeChat(chat!, { pinned: !chat!.pinned_at }) },
      { id: 'window', name: 'Open in a new window', order: 30, run: ([chat]) => void window.open(addressOf(chat!.id), '_blank', 'noopener') },
      { id: 'archive', name: 'Archive', many: true, order: 80, when: chats => !chats[0]!.archived_at, run: chats => void archive(chats, true) },
      { id: 'unarchive', name: 'Move back from the archive', many: true, order: 80, when: chats => Boolean(chats[0]!.archived_at), run: chats => void archive(chats, false) },
      { id: 'delete', name: 'Delete', many: true, danger: true, run: remove },
    ],
    messageAction: [
      { id: 'copy', name: 'Copy', icon: 'copy', on: 'both', order: 10, run: copyMessage },
      { id: 'edit', name: 'Edit', icon: 'edit', on: 'question', order: 20, run: (message, chat) => chat.startEditing(message.id) },
      { id: 'again', name: 'Try again', icon: 'retry', on: 'reply', order: 20, when: (message, chat) => isWhole(message) && isAnswer(message, chat), run: (message, chat) => chat.again(message.id) },
      { id: 'branch', name: 'Continue from here in a new chat', on: 'both', order: 90, run: branch },
    ],
    pictureAction: [
      { id: 'copy', name: 'Copy', icon: 'copy', order: 20, run: ({ id }) => copyPicture(fileAddress(id)) },
      { id: 'download', name: 'Download', icon: 'download', order: 30, run: ({ id, name }) => save(name, fileAddress(id)) },
    ],
    messageNote: [{ id: 'model', view: ReplyNote, order: 10 }],
    part: parts,
    composerPart: [
      { id: 'asking', view: Asking, order: 10 },
      { id: 'waiting', view: WaitingList, order: 20 },
      { id: 'pieces', view: Pieces, order: 90 },
    ],
  },
}
