import './tools.css'
import { told } from '../../chat/steps'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { ServerSwitches, ToolsButton } from './chat'

export const toolsModule: Module = {
  id: 'tools',
  name: 'Tools',
  about: 'What models may do, and tool servers for everything Podium cannot do by itself.',
  fixed: true,
  fills: {
    page: [
      { path: '/settings/tools/:id', view: lazily(() => import('./server').then(module => module.ServerPage)) },
      // A service sends the browser back here after the person has signed in there.
      { path: '/sign-in/finish/:service', view: lazily(() => import('./sign-in').then(module => module.FinishSignIn)) },
    ],
    settingsPage: [
      {
        id: 'tools',
        name: 'Tools',
        order: 40,
        words: 'mcp server search engine web python permission allow',
        view: lazily(() => import('./page').then(module => module.ToolsPage)),
      },
    ],
    composerButton: [{ id: 'tools', side: 'left', order: 30, view: ToolsButton }],
    chatSwitch: [{ id: 'servers', order: 30, view: ServerSwitches }],
    toolView: [
      { tools: ['find_tools'], line: part => told(part, 'Looking for a tool', 'Looked for a tool', part.input.query) },
      // Podium shows it under the name of the tool that is really used.
      { tools: ['call_tool'], line: part => ({ title: part.title, note: part.server?.name }) },
    ],
  },
}
