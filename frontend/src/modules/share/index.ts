import './share.css'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'

export const shareModule: Module = {
  id: 'share',
  name: 'Other apps',
  about: 'Lets apps such as Claude Code or Cursor use your chats, files and models.',
  fixed: true,
  works: ({ guest }) => !guest,
  fills: {
    settingsPage: [
      {
        id: 'apps',
        name: 'Other apps',
        order: 45,
        words: 'mcp server share token claude code cursor codex',
        view: lazily(() => import('./page').then(module => module.SharePage)),
      },
    ],
  },
}
