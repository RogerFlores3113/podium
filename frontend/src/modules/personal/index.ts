import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'

export const personalModule: Module = {
  id: 'personal',
  name: 'General',
  about: 'What models know about you, and how they should answer.',
  fixed: true,
  fills: {
    settingsPage: [
      {
        id: 'general',
        name: 'General',
        order: 10,
        words: 'about you instructions enter key names titles',
        view: lazily(() => import('./page').then(module => module.GeneralPage)),
      },
    ],
  },
}
