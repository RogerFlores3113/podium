import { beforeEach, expect, test } from 'vitest'
import type { Offer } from '../../api/schema'
import type { Project, Skill, UserSettings } from '../../api/types'
import { settings } from '../../core/settings'
import { signInAs, someone } from '../../testing/people'
import { withServer } from '../../testing/server'
import { apply, hasPlace, isOpen, nameOf, replaces, textOf, type Here } from './offers'

const held = withServer()
beforeEach(() => signInAs(someone({ about: '', instructions: 'Be brief.', memory: false, ui: { theme: 'dark' } })))

const offer = (kind: Offer['kind'], name: string, change: Offer['change'], id: string | null = null): Offer => ({ kind, id, name, change })
const here = (): Here => ({
  settings: settings() as UserSettings,
  projects: [{ id: 'p1', name: 'Garden', instructions: 'Think of frost.' }] as Project[],
  skills: [
    { id: 's1', name: 'letters', enabled: false },
    { id: 's2', name: 'plans', enabled: true },
  ] as Skill[],
})

test('only what would change something is still open', () => {
  const open = (one: Offer) => isOpen(one, here())
  expect(open(offer('settings', 'instructions', { instructions: 'Be long.' }))).toBe(true)
  expect(open(offer('settings', 'instructions', { instructions: 'Be brief.' }))).toBe(false)
  expect(open(offer('settings', 'ui', { ui: { theme: 'dark' } }))).toBe(false)
  expect(open(offer('settings', 'ui', { ui: { theme: 'dark', width: 'wide' } }))).toBe(true)
  expect(open(offer('project', 'Garden', { instructions: 'Think of snails.' }, 'p1'))).toBe(true)
  expect(open(offer('project', 'Garden', { instructions: 'Think of frost.' }, 'p1'))).toBe(false)
  expect(open(offer('project', 'Deleted since', { instructions: 'x' }, 'p9'))).toBe(false)
  expect(open(offer('skill', 'letters', { enabled: true }, 's1'))).toBe(true)
  expect(open(offer('skill', 'plans', { enabled: true }, 's2'))).toBe(false)
})

test('what would be lost is said before', () => {
  expect(replaces(offer('settings', 'instructions', { instructions: 'Be long.' }), here())).toBe(true)
  expect(replaces(offer('settings', 'about', { about: 'I garden.' }), here())).toBe(false)
  expect(replaces(offer('settings', 'memory', { memory: true }), here())).toBe(false)
  expect(replaces(offer('project', 'Garden', { instructions: 'x' }, 'p1'), here())).toBe(true)
})

test('every offer has words', () => {
  expect([nameOf(offer('settings', 'about', { about: 'I garden.' })), textOf(offer('settings', 'about', { about: 'I garden.' }))]).toEqual(['About you', 'I garden.'])
  expect(textOf(offer('settings', 'memory', { memory: true }))).toBe('On')
  expect(textOf(offer('settings', 'name_chats', { name_chats: 'first_words' }))).toBe('By their first words')
  expect(textOf(offer('settings', 'ui', { ui: { theme: 'dark' } }))).toBe('')
  expect(nameOf(offer('skill', 'letters', { enabled: true }, 's1'))).toBe('The skill /letters')
  expect(nameOf(offer('settings', 'from_a_later_version', {}))).toBe('from_a_later_version')
})

test('an offer goes to where it belongs', async () => {
  held.server
    .on('PATCH /settings', ({ body }) => ({ ...settings(), ...body }))
    .on('PATCH /projects/{project_id}', {})
    .on('PATCH /skills/{skill_id}', {})
  await apply(offer('settings', 'instructions', { instructions: 'Be long.' }))
  await apply(offer('project', 'Garden', { instructions: 'Think of snails.' }, 'p1'))
  await apply(offer('skill', 'letters', { enabled: true }, 's1'))
  expect(settings()!.instructions).toBe('Be long.')
  expect(held.server.to('PATCH /projects/{project_id}')[0]).toMatchObject({ path: '/api/projects/p1', body: { instructions: 'Think of snails.' } })
  expect(held.server.to('PATCH /skills/{skill_id}')[0]).toMatchObject({ path: '/api/skills/s1', body: { enabled: true } })
})

test('an offer for something that was deleted since has no place any more', () => {
  expect(hasPlace(offer('settings', 'about', { about: 'x' }), here())).toBe(true)
  expect(hasPlace(offer('skill', 'plans', { enabled: true }, 's2'), here())).toBe(true)
  expect(hasPlace(offer('project', 'Deleted since', { instructions: 'x' }, 'p9'), here())).toBe(false)
})
