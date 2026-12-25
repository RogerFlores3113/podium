import { current } from '../../chat/open'
import { hostOf } from '../../chat/view/parts'
import { told } from '../../chat/steps'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { WebButton } from './button'
import { Results } from './results'

export const webModule: Module = {
  id: 'web',
  name: 'Web search',
  about: 'Lets models search the web and read pages, with the sources under the answer.',
  tools: ['web_search', 'read_page'],
  whenOff: { web: false },
  fills: {
    composerButton: [{ id: 'web', side: 'left', order: 20, view: WebButton }],
    settingsPart: [{ id: 'web', page: 'tools', order: 20, view: lazily(() => import('./engine').then(module => module.SearchEngine)) }],
    command: [
      {
        id: 'web',
        name: 'Web search on or off',
        when: () => current.get() !== null,
        run() {
          const { composer } = current.get()!
          composer.set({ web: !composer.state.get().options.web })
        },
      },
    ],
    toolView: [
      { tools: ['web_search'], line: part => told(part, 'Searching the web', 'Searched the web', part.input.query), view: Results },
      { tools: ['read_page'], line: part => told(part, 'Reading a page', 'Read a page', part.sources[0]?.title || hostOf(String(part.input.url))) },
    ],
  },
}
