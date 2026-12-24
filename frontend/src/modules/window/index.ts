import { closePanel, panel, toggleSidebar } from '../../core/layout'
import type { Module, Theme } from '../../core/module'

const themes: Theme[] = [
  { id: 'podium', name: 'Podium', dark: false },
  { id: 'podium-dark', name: 'Podium dark', dark: true },
  { id: 'sunset', name: 'Sunset', dark: false },
  { id: 'forest', name: 'Forest', dark: false },
  { id: 'ocean', name: 'Ocean', dark: false },
  { id: 'midnight', name: 'Midnight', dark: true },
  { id: 'classic', name: 'Classic', dark: false },
  { id: 'classic-dark', name: 'Classic dark', dark: true },
]

export const windowModule: Module = {
  id: 'window',
  name: 'Window',
  about: 'The frame around everything: sidebar, panel, themes.',
  fixed: true,
  fills: {
    theme: themes,
    command: [
      { id: 'sidebar', name: 'Show or hide the sidebar', keys: 'mod+b', run: toggleSidebar },
      { id: 'closePanel', name: 'Close the panel', keys: 'escape', when: () => panel.get() !== null, run: closePanel },
    ],
  },
}
