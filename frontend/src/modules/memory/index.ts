import { told } from '../../chat/steps'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { MemorySwitch } from './switch'

export const memoryModule: Module = {
  id: 'memory',
  name: 'Memory',
  about: 'Keeps lasting facts about you for all chats, where you can read and change them.',
  tools: ['save_memory', 'search_memories', 'search_chats', 'read_chat'],
  whenOff: { memory: false },
  fills: {
    settingsPage: [
      {
        id: 'memory',
        name: 'Memory',
        order: 50,
        words: 'remember facts preferences earlier past chats',
        view: lazily(() => import('./page').then(module => module.MemoryPage)),
      },
    ],
    chatSwitch: [{ id: 'memory', order: 20, view: MemorySwitch }],
    toolView: [
      { tools: ['save_memory'], line: part => told(part, 'Saving a memory', 'Saved a memory', part.input.content) },
      { tools: ['search_memories'], line: part => told(part, 'Searching memories', 'Searched memories', part.input.query) },
      { tools: ['search_chats'], line: part => told(part, 'Searching earlier chats', 'Searched earlier chats', part.input.query) },
      { tools: ['read_chat'], line: part => told(part, 'Reading an earlier chat', 'Read an earlier chat', part.data?.title) },
    ],
  },
}
