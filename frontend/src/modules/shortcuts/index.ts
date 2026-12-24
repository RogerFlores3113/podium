import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { navigate } from '../../core/router'

export const shortcutsModule: Module = {
  id: 'shortcuts',
  name: 'Shortcuts',
  about: 'The list of all keys, and other keys for what you use often.',
  fills: {
    settingsPage: [
      {
        id: 'shortcuts',
        name: 'Shortcuts',
        order: 80,
        words: 'keys keyboard',
        view: lazily(() => import('./page').then(module => module.ShortcutsPage)),
      },
    ],
    command: [{ id: 'shortcuts', name: 'Show all shortcuts', keys: 'mod+/', run: () => navigate('/settings/shortcuts') }],
  },
}
