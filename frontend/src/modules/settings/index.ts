import './settings.css'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { navigate } from '../../core/router'

const page = lazily(() => import('./page').then(module => module.SettingsPage))

export const settingsModule: Module = {
  id: 'settings',
  name: 'Settings',
  about: 'The pages where everything is set.',
  fixed: true,
  fills: {
    page: [
      { path: '/settings', view: page },
      { path: '/settings/:id', view: page },
    ],
    command: [{ id: 'settings', name: 'Settings', keys: 'mod+,', run: () => navigate('/settings') }],
  },
}
