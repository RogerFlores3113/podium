// Things in an export that would change what models are told. Podium takes none of them by itself.
import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import type { Offer } from '../../api/schema'
import type { Project, Skill, UserSettings } from '../../api/types'
import { changeSettings } from '../../core/settings'
import { toast } from '../../core/toasts'

export interface Here {
  settings: UserSettings
  projects: readonly Project[]
  skills: readonly Skill[]
}

const NAMES: Record<string, string> = {
  about: 'About you',
  instructions: 'Your instructions for every chat',
  name_chats: 'How chats get their names',
  memory: 'Remember things about you',
  memory_from_chats: 'Learn from finished chats',
  past_chats: 'Look things up in earlier chats',
  ui: 'Looks and shortcuts',
}

export function nameOf({ kind, name }: Offer): string {
  if (kind === 'project') return `Instructions of the project ${name}`
  return kind === 'skill' ? `The skill /${name}` : (NAMES[name] ?? name)
}

/** What it says, or what it switches. */
export function textOf({ kind, change }: Offer): string {
  if (kind === 'skill') return 'On, so that models can use it'
  const value = Object.values(change)[0]
  if (typeof value === 'boolean') return value ? 'On' : 'Off'
  if (value === 'model') return 'A model names them'
  if (value === 'first_words') return 'By their first words'
  return typeof value === 'string' ? value : ''
}

/** The project or the skill it is for can have been deleted since. */
export function hasPlace({ kind, id }: Offer, { projects, skills }: Here): boolean {
  return kind === 'settings' || (kind === 'project' ? projects : skills).some(one => one.id === id)
}

/** Whether it still would change something here. */
export function isOpen({ kind, id, change }: Offer, { settings, projects, skills }: Here): boolean {
  if (kind === 'skill') return skills.some(skill => skill.id === id && !skill.enabled)
  if (kind === 'project') return projects.some(project => project.id === id && project.instructions !== change.instructions)
  const now = settings as unknown as Record<string, unknown>
  return Object.entries(change).some(([name, value]) =>
    name === 'ui' ? Object.entries(value as object).some(([key, one]) => !isSame(settings.ui[key], one)) : !isSame(now[name], value),
  )
}

const isSame = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** What stands here now and would be gone. */
export function replaces({ kind, id, change }: Offer, { settings, projects }: Here): boolean {
  if (kind === 'project') return Boolean(projects.find(project => project.id === id)?.instructions)
  return ('about' in change && settings.about !== '') || ('instructions' in change && settings.instructions !== '')
}

export async function apply({ kind, id, change }: Offer): Promise<void> {
  if (kind === 'settings') return void (await changeSettings(change as Partial<UserSettings>))
  try {
    if (kind === 'project') await call('PATCH /projects/{project_id}', { project_id: id!, body: change })
    else await call('PATCH /skills/{skill_id}', { skill_id: id!, body: change })
    changed('/projects', '/skills')
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}
