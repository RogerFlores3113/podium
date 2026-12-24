import './models.css'
import { knownOffers } from '../../chat/models'
import { current } from '../../chat/open'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { AgainWith, askingAgain } from './again'
import { isPicking, lookForModels, ModelButton } from './picker'

export const modelsModule: Module = {
  id: 'models',
  name: 'Models',
  about: 'Connections to providers and to models on this computer, and which one answers.',
  fixed: true,
  start: () => isPicking.subscribe(() => isPicking.get() && lookForModels(knownOffers())),
  fills: {
    page: [{ path: '/settings/models/:id', view: lazily(() => import('./connection').then(module => module.ConnectionPage)) }],
    settingsPage: [{ id: 'models', name: 'Models', order: 30, view: lazily(() => import('./page').then(module => module.ModelsPage)) }],
    firstRun: [{ id: 'connect', view: lazily(() => import('./first-run').then(module => module.FirstRun)) }],
    messageAction: [
      {
        id: 'againWith',
        name: 'Try again with another model',
        on: 'reply',
        order: 30,
        when: ({ parent_id }) => parent_id !== null && knownOffers().length > 1,
        run: (message, chat, anchor) => askingAgain.set({ message, chat, anchor }),
      },
    ],
    overlay: [{ id: 'againWith', view: AgainWith }],
    composerButton: [{ id: 'model', side: 'right', order: 10, view: ModelButton }],
    command: [{ id: 'pickModel', name: 'Choose a model', keys: 'ctrl+shift+m', when: () => current.get() !== null && knownOffers().length > 0, run: () => isPicking.set(true) }],
  },
}
