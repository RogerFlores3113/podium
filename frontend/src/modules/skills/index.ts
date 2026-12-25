import { dataOf } from '../../api/data'
import { told } from '../../chat/steps'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'

export const skillsModule: Module = {
  id: 'skills',
  name: 'Skills',
  about: 'Instructions that a model loads by itself when they fit what you ask for.',
  tools: ['use_skill'],
  fills: {
    settingsPage: [
      {
        id: 'skills',
        name: 'Skills',
        order: 54,
        words: 'SKILL.md instructions abilities',
        view: lazily(() => import('./page').then(module => module.SkillsPage)),
      },
    ],
    slash: [
      {
        id: 'skills',
        name: 'Skills',
        order: 20,
        async find(text) {
          const skills = await dataOf('GET /skills')
          return skills
            .filter(skill => skill.enabled && skill.name.includes(text.toLowerCase()))
            .map(({ id, name, description }) => ({
              id,
              name,
              note: description,
              run(composer) {
                composer.add({ id: `skill:${name}`, name: `/${name}`, note: 'Skill', part: { type: 'skill', name } })
                composer.focus()
              },
            }))
        },
      },
    ],
    toolView: [{ tools: ['use_skill'], line: part => told(part, 'Loading a skill', 'Used a skill', part.input.name) }],
  },
}
