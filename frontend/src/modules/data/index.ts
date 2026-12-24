import { API } from '../../api/client'
import type { Chat } from '../../api/types'
import { lazily } from '../../core/lazily'
import { me } from '../../core/me'
import type { Module } from '../../core/module'
import { save } from '../../ui/save'

const download = (format: 'markdown' | 'json') => ([chat]: Chat[]) =>
  save(chat!.title || 'Chat', `${API}/chats/${chat!.id}/export?format=${format}&key=${me.get()!.files_key}`)

export const dataModule: Module = {
  id: 'data',
  name: 'Your data',
  about: 'Brings chats along from ChatGPT, Claude or another Podium, and lets you take everything with you.',
  fills: {
    settingsPage: [{ id: 'data', name: 'Your data', order: 90, view: lazily(() => import('./page').then(module => module.DataPage)) }],
    chatAction: [
      { id: 'markdown', name: 'Download as text', order: 60, run: download('markdown') },
      { id: 'json', name: 'Download for another Podium', order: 61, run: download('json') },
    ],
  },
}
