import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { Fullness } from './fullness'

/** What the models read, wrote and cost, and how full the chat on the page is. */
export const usageModule: Module = {
  id: 'usage',
  name: 'Usage',
  about: 'Adds up tokens and costs, and tells when a chat fills most of what its model can read.',
  fills: {
    settingsPage: [
      {
        id: 'usage',
        name: 'Usage',
        order: 75,
        words: 'cost price money tokens spend bill',
        view: lazily(() => import('./page').then(module => module.UsagePage)),
      },
    ],
    composerButton: [{ id: 'fullness', side: 'right', order: 5, view: Fullness }],
  },
}
