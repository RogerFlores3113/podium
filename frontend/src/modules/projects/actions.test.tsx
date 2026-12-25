import { act, screen, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { expect, test } from 'vitest'
import type { Project } from '../../api/types'
import { command } from '../../core/commands'
import { slot } from '../../core/registry'
import { chat } from '../../testing/chats'
import { fileOut } from '../../testing/files'
import { refusal, settled } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const project = (id: string, name: string, more: Partial<Project> = {}): Project => ({
  id,
  name,
  instructions: '',
  settings: {},
  pinned_at: null,
  chats: 0,
  files: 0,
  created_at: '2026-12-24T10:00:00Z',
  updated_at: new Date().toISOString(),
  ...more,
})

/** The page of all projects, with a server that remembers what is changed. */
async function visitAll(...all: Project[]): Promise<UserEvent> {
  window.server
    .on('GET /projects', () => all)
    .on('PATCH /projects/{project_id}', ({ path, body: { pinned, ...plain } }) => {
      const at = all.findIndex(({ id }) => path.endsWith(id))
      return (all[at] = { ...all[at]!, ...plain, ...(pinned !== undefined && { pinned_at: pinned ? '2026-12-24T10:00:00Z' : null }) })
    })
  const user = await window.visit('/projects')
  await screen.findByRole('heading', { name: 'Projects', level: 1 })
  await act(settled)
  return user
}
const main = () => within(screen.getByRole('main'))
const names = () => main().getAllByRole('link').map(link => link.textContent)
async function choose(user: UserEvent, name: string, entry: string): Promise<void> {
  await user.click(main().getByRole('button', { name: `Menu of ${name}` }))
  await user.click(screen.getByRole('menuitem', { name: entry }))
  await act(settled)
}

test('all projects are listed with what is in them', async () => {
  await visitAll(project('g', 'Garden', { chats: 2, files: 1 }), project('k', 'Kitchen', { chats: 1 }))
  expect(main().getAllByRole('listitem').map(row => row.textContent)).toEqual(['Garden2 chats · 1 file · just now', 'Kitchen1 chat · just now'])
  expect(main().getByRole('link', { name: 'Garden' }).getAttribute('href')).toBe('/projects/g')
})

test('without any project it says what they are for', async () => {
  await visitAll()
  expect(main().getByText('Chats that belong together, with instructions and files of their own.')).toBeTruthy()
  expect(main().queryByRole('list')).toBeNull()
})

test('projects that cannot be loaded say why, and are there after another try', async () => {
  window.server.on('GET /projects', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/projects')
  expect((await main().findByRole('alert')).textContent).toContain('The disk is full.')
  window.server.on('GET /projects', [project('g', 'Garden')])
  await user.click(main().getByRole('button', { name: 'Try again' }))
  await act(settled)
  expect(main().queryByRole('alert')).toBeNull()
  expect(names()).toEqual(['Garden'])
})

test('a project gets another name', async () => {
  const user = await visitAll(project('g', 'Garden'))
  await choose(user, 'Garden', 'Rename')
  await user.clear(screen.getByLabelText('Name'))
  await user.type(screen.getByLabelText('Name'), 'Balcony{Enter}')
  await act(settled)
  expect(names()).toEqual(['Balcony'])
  expect(window.server.to('PATCH /projects/{project_id}').map(({ body }) => body)).toEqual([{ name: 'Balcony' }])
})

test('a project whose name was left as it is, is not saved', async () => {
  const user = await visitAll(project('g', 'Garden'))
  await choose(user, 'Garden', 'Rename')
  await user.keyboard('{Enter}')
  await act(settled)
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(window.server.to('PATCH /projects/{project_id}')).toEqual([])
})

test('a project is pinned and unpinned from the same place in its menu', async () => {
  const user = await visitAll(project('g', 'Garden'))
  await choose(user, 'Garden', 'Pin')
  await choose(user, 'Garden', 'Unpin')
  expect(window.server.to('PATCH /projects/{project_id}').map(({ body }) => body)).toEqual([{ pinned: true }, { pinned: false }])
})

test('a project that cannot be renamed keeps its name and says why', async () => {
  const user = await visitAll(project('g', 'Garden'))
  window.server.on('PATCH /projects/{project_id}', () => refusal(409, 'name_taken', 'There is a project with this name.'))
  await choose(user, 'Garden', 'Rename')
  await user.type(screen.getByLabelText('Name'), 'Balcony{Enter}')
  await act(settled)
  expect(screen.getByText('There is a project with this name.')).toBeTruthy()
  expect(names()).toEqual(['Garden'])
})

test('a project is deleted only after a yes, and its place in the list goes with it', async () => {
  const all = [project('g', 'Garden'), project('k', 'Kitchen')]
  const user = await visitAll(...all)
  window.server.on('GET /projects', () => all).on('DELETE /projects/{project_id}', () => (all.shift(), null))
  await choose(user, 'Garden', 'Delete')
  const dialog = () => within(screen.getByRole('dialog', { name: 'Delete Garden?' }))
  expect(dialog().getByText('Its chats stay in your list.')).toBeTruthy()
  await user.click(dialog().getByRole('button', { name: 'Cancel' }))
  expect(window.server.to('DELETE /projects/{project_id}')).toEqual([])
  await choose(user, 'Garden', 'Delete')
  await user.click(dialog().getByRole('button', { name: 'Delete' }))
  await act(settled)
  expect(window.server.to('DELETE /projects/{project_id}').map(({ path }) => path)).toEqual(['/api/projects/g'])
  expect(names()).toEqual(['Kitchen'])
  expect(location.pathname).toBe('/projects')
})

test('a project that cannot be deleted stays, with the reason', async () => {
  const user = await visitAll(project('g', 'Garden'))
  window.server.on('DELETE /projects/{project_id}', () => refusal(500, 'internal', 'The disk is full.'))
  await choose(user, 'Garden', 'Delete')
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }))
  await act(settled)
  expect(screen.getByText('The disk is full.')).toBeTruthy()
  expect(names()).toEqual(['Garden'])
})

test('a new project can be made from any page, and nothing is made without a name', async () => {
  window.server.on('POST /projects', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/files')
  const ask = () => act(() => command('newProject')!.run())
  ask()
  await user.click(within(screen.getByRole('dialog', { name: 'New project' })).getByRole('button', { name: 'Cancel' }))
  expect(window.server.to('POST /projects')).toEqual([])
  ask()
  await user.type(screen.getByLabelText('Name'), 'Garden{Enter}')
  await act(settled)
  expect(screen.getByText('The disk is full.')).toBeTruthy()
  expect(location.pathname).toBe('/files')
})

test('a project is found by a part of its name, in any case, and opens', async () => {
  await visitAll(project('g', 'Garden'), project('k', 'Kitchen garden'), project('t', 'Taxes'))
  const finder = slot('finder').find(({ id }) => id === 'projects')!
  const found = await finder.find('GARD')
  expect(found.map(({ name }) => name)).toEqual(['Garden', 'Kitchen garden'])
  expect(await finder.find('beans')).toEqual([])
  await act(async () => {
    found[1]!.run()
    await settled()
  })
  expect(location.pathname).toBe('/projects/k')
  expect(await screen.findByRole('heading', { name: 'Kitchen garden', level: 1 })).toBeTruthy()
})

test('chats that could not be moved are told about', async () => {
  window.server
    .on('GET /chats', { pinned: [], chats: [chat('1')], more: false })
    .on('POST /chats/change', () => refusal(404, 'not_found', 'This project does not exist any more.'))
  const user = await visitAll(project('g', 'Garden'))
  await user.click(screen.getByRole('button', { name: 'Menu of Chat 1' }))
  await user.click(screen.getByRole('menuitem', { name: 'Move to a project' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Garden' }))
  await act(settled)
  expect(screen.getByText('This project does not exist any more.')).toBeTruthy()
})

test('a file that could not be moved is told about', async () => {
  window.server
    .on('GET /projects', [project('g', 'Garden')])
    .on('GET /files', [fileOut()])
    .on('PATCH /files/{file_id}', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/files')
  await user.click(await screen.findByRole('button', { name: 'Menu of report.pdf' }))
  await user.click(screen.getByRole('menuitem', { name: 'Move to a project' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Garden' }))
  await act(settled)
  expect(window.server.to('PATCH /files/{file_id}').map(({ body }) => body)).toEqual([{ project_id: 'g' }])
  expect(screen.getByText('The disk is full.')).toBeTruthy()
})
