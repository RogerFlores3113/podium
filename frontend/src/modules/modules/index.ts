import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'

/** The page that switches the others on and off. */
export const modulesModule: Module = {
  id: 'modules',
  name: 'Modules',
  about: 'Switches parts of Podium on and off.',
  fixed: true,
  fills: {
    settingsPage: [
      {
        id: 'modules',
        name: 'Modules',
        order: 70,
        words: 'features plugins extensions switch off',
        view: lazily(() => import('./page').then(module => module.ModulesPage)),
      },
    ],
  },
}
