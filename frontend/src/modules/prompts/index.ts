import './prompts.css'
import { dataOf } from '../../api/data'
import type { UserPart } from '../../api/types'
import { textOf } from '../../chat/view/question'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { editing, insert, PromptDialogs } from './dialogs'

export const promptsModule: Module = {
  id: 'prompts',
  name: 'Prompts',
  about: 'Text you use again and again. Type / in an empty message to get it.',
  fills: {
    settingsPage: [
      {
        id: 'prompts',
        name: 'Prompts',
        order: 52,
        words: 'saved templates slash reuse',
        view: lazily(() => import('./page').then(module => module.PromptsPage)),
      },
    ],
    overlay: [{ id: 'prompts', view: PromptDialogs }],
    slash: [
      {
        id: 'prompts',
        name: 'Prompts',
        order: 10,
        async find(text) {
          const prompts = await dataOf('GET /prompts')
          const wanted = text.toLowerCase()
          return prompts
            .filter(prompt => prompt.name.includes(wanted))
            .toSorted((a, b) => a.name.indexOf(wanted) - b.name.indexOf(wanted))
            .map(prompt => ({ id: prompt.id, name: prompt.name, note: prompt.content.split('\n', 1)[0], run: composer => insert(prompt, composer) }))
        },
      },
    ],
    finder: [
      {
        id: 'prompts',
        name: 'Prompts',
        order: 60,
        async find(text) {
          const prompts = await dataOf('GET /prompts')
          const found = prompts.filter(({ name, content }) => `${name}\n${content}`.toLowerCase().includes(text.toLowerCase()))
          return found.map(prompt => ({ id: prompt.id, name: prompt.name, note: prompt.content.split('\n', 1)[0], run: () => editing.set(prompt) }))
        },
      },
    ],
    command: [{ id: 'newPrompt', name: 'New prompt', run: () => editing.set({ name: '', content: '' }) }],
    messageAction: [
      {
        id: 'savePrompt',
        name: 'Save as a prompt',
        on: 'question',
        order: 60,
        when: message => textOf(message.parts as UserPart[]).trim() !== '',
        run: message => editing.set({ name: '', content: textOf(message.parts as UserPart[]) }),
      },
    ],
  },
}
