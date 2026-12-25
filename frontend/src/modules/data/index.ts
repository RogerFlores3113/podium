import type { Chat } from '../../api/types'
import { onThisChat } from '../../chat/commands'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { download } from './download'

const downloadAs = (format: 'markdown' | 'json') => ([chat]: Chat[]) =>
  download(chat!.title || 'Chat', `/chats/${chat!.id}/export?format=${format}`)

export const dataModule: Module = {
  id: 'data',
  name: 'Your data',
  about: 'Brings chats along from ChatGPT, Claude or another Podium, and lets you take everything with you.',
  fills: {
    settingsPage: [{ id: 'data', name: 'Your data', order: 90, view: lazily(() => import('./page').then(module => module.DataPage)) }],
    chatAction: [
      { id: 'markdown', name: 'Download as text', order: 60, run: downloadAs('markdown') },
      { id: 'json', name: 'Download for another Podium', order: 61, run: downloadAs('json') },
    ],
    command: [onThisChat('downloadChat', 'Download this chat as text', chat => downloadAs('markdown')([chat]))],
  },
}
