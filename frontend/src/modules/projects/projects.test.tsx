import { act, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Project } from '../../api/types'
import { chat } from '../../testing/chats'
import { settled } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const project = (id: string, more: Partial<Project> = {}): Project => ({
  id,
  name: `Project ${id}`,
  instructions: '',
  settings: {},
  pinned_at: null,
  chats: 0,
  files: 0,
  created_at: '2026-12-24T10:00:00Z',
  updated_at: '2026-12-24T10:00:00Z',
  ...more,
})
const sidebar = () => screen.getByRole('navigation', { name: 'Podium' })

test('a new project gets a name and opens', async () => {
  const all: Project[] = []
  window.server.on('GET /projects', () => all)
  window.server.on('POST /projects', ({ body }) => (all.push(project('new', { name: body.name })), all[0]))
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: 'New project' }))
  await user.type(screen.getByLabelText('Name'), 'Garden{Enter}')
  await act(settled)
  expect(location.pathname).toBe('/projects/new')
  expect(await screen.findByRole('heading', { name: 'Garden' })).toBeTruthy()
})

test('a message written on the page of a project starts a chat in it', async () => {
  window.server.on('GET /projects', [project('p')])
  window.server.on('POST /runs', () => new Promise(() => {}))
  const user = await window.visit('/projects/p')
  await user.type(await screen.findByRole('textbox', { name: 'Message' }), 'Hello{Enter}')
  const { chat: start, chat_id } = window.server.to('POST /runs')[0]!.body
  expect(start.project_id).toBe('p')
  expect(location.pathname).toBe(`/c/${chat_id}`)
})

test('instructions save themselves', async () => {
  window.server.on('GET /projects', [project('p', { instructions: 'Metric.' })])
  window.server.on('PATCH /projects/{project_id}', ({ body }) => project('p', body))
  const user = await window.visit('/projects/p')
  const field = await screen.findByLabelText('Instructions')
  await user.type(field, ' No peat.')
  await user.tab()
  expect(window.server.to('PATCH /projects/{project_id}')[0]!.body).toEqual({ instructions: 'Metric. No peat.' })
})

test('chats are moved into a project and out of it', async () => {
  window.server
    .on('GET /projects', [project('p'), project('q')])
    .on('GET /chats', { pinned: [], chats: [chat('1', { project_id: 'p' })], more: false })
    .on('POST /chats/change', null)
  const user = await window.visit('/chats')
  const open = async () => {
    await user.click(within(sidebar()).getByRole('button', { name: 'Menu of Chat 1' }))
    await user.click(screen.getByRole('menuitem', { name: 'Move to a project' }))
    return screen.getByRole('dialog', { name: 'Move to a project' })
  }
  let dialog = await open()
  expect(within(dialog).getByRole<HTMLButtonElement>('button', { name: /Project p/ }).disabled).toBe(true)
  await user.click(within(dialog).getByRole('button', { name: 'Project q' }))
  dialog = await open()
  await user.click(within(dialog).getByRole('button', { name: 'No project' }))
  expect(window.server.to('POST /chats/change').map(asked => asked.body)).toEqual([
    { ids: ['1'], project_id: 'q' },
    { ids: ['1'], project_id: null },
  ])
})

test('deleting a project says what happens to its files and chats, and leaves its page', async () => {
  window.server.on('GET /projects', [project('p', { files: 2 })]).on('DELETE /projects/{project_id}', null)
  const user = await window.visit('/projects/p')
  await user.click(await screen.findByRole('button', { name: 'Project' }))
  await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
  expect(screen.getByText('Its 2 files will be deleted. Its chats stay in your list.')).toBeTruthy()
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }))
  await act(settled)
  expect(location.pathname).toBe('/')
})

test('a project that is gone says so', async () => {
  await window.visit('/projects/gone')
  expect(await screen.findByText('This project does not exist any more.')).toBeTruthy()
})

test('a chat says which project it belongs to', async () => {
  window.server.on('GET /projects', [project('p', { name: 'Garden' })])
  window.server.on('GET /chats/{chat_id}', { chat: chat('1', { project_id: 'p' }), messages: [], run: null })
  await window.visit('/c/1')
  const main = screen.getByRole('main')
  expect((await within(main).findByRole('link', { name: 'Garden' })).getAttribute('href')).toBe('/projects/p')
})
