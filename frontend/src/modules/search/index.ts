import './search.css'
import type { Module } from '../../core/module'
import { isSearching, SearchWindow } from './window'

export const searchModule: Module = {
  id: 'search',
  name: 'Search',
  about: 'Finds chats, messages and everything there is to do from one place.',
  fills: {
    sidebarRow: [{ id: 'search', name: 'Search', command: 'search', order: 20 }],
    overlay: [{ id: 'search', view: SearchWindow }],
    command: [{ id: 'search', name: 'Search', keys: 'mod+k', hidden: true, run: () => isSearching.set(now => !now) }],
  },
}
