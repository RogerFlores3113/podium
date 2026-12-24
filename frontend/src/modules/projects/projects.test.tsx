import { act, fireEvent, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { Project } from '../../api/types'
import { chat } from '../../testing/chats'
import { fileOut, transfer } from '../../testing/files'
import { refusal, settled } from '../../testing/server'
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

test('a chat is dragged from the list onto a project, and goes back when that was a mistake', async () => {
  window.server
    .on('GET /projects', [project('p'), project('q', { name: 'Garden' })])
    .on('GET /chats', { pinned: [], chats: [chat('1', { project_id: 'p' })], more: false })
    .on('POST /chats/change', null)
  const user = await window.visit('/')
  const held = new Map<string, string>()
  const dataTransfer = { setData: (type: string, value: string) => held.set(type, value), getData: (type: string) => held.get(type) ?? '', get types() { return [...held.keys()] } }
  const [row, garden] = ['Chat 1', 'Garden'].map(name => within(sidebar()).getByRole('link', { name }))
  fireEvent.dragStart(row!, { dataTransfer })
  expect(fireEvent.dragOver(garden!, { dataTransfer })).toBe(false) // it takes chats
  fireEvent.drop(garden!, { dataTransfer })
  await act(settled)
  await user.click(await screen.findByRole('button', { name: 'Undo' }))
  await act(settled)
  expect(window.server.to('POST /chats/change').map(asked => asked.body)).toEqual([
    { ids: ['1'], project_id: 'q' },
    { ids: ['1'], project_id: 'p' },
  ])
})

test('a chat that is dropped on its own project stays there, and other things are not taken', async () => {
  window.server.on('GET /projects', [project('p')]).on('GET /chats', { pinned: [], chats: [chat('1', { project_id: 'p' })], more: false })
  await window.visit('/')
  const held = new Map<string, string>()
  const dataTransfer = { setData: (type: string, value: string) => held.set(type, value), getData: (type: string) => held.get(type) ?? '', get types() { return [...held.keys()] } }
  const [row, target] = ['Chat 1', 'Project p'].map(name => within(sidebar()).getByRole('link', { name }))
  expect(fireEvent.dragOver(target!, { dataTransfer: transfer({ texts: { 'text/plain': 'Hello' } }) })).toBe(true)
  fireEvent.dragStart(row!, { dataTransfer })
  fireEvent.drop(target!, { dataTransfer })
  await act(settled)
  expect(window.server.to('POST /chats/change')).toEqual([])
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

test('a project with many chats shows the older ones too', async () => {
  const at = (id: string) => chat(id, { project_id: 'p', updated_at: '2026-12-01T10:00:00Z' })
  window.server.on('GET /projects', [project('p')]).on('GET /chats', ({ path }) => {
    if (!path.includes('project_id=p')) return { pinned: [], chats: [], more: false }
    return path.includes('limit=500') ? { pinned: [], chats: [at('1'), at('2')], more: false } : { pinned: [], chats: [at('1')], more: true }
  })
  const user = await window.visit('/projects/p')
  await user.click(await screen.findByRole('button', { name: 'Show older chats' }))
  const list = screen.getByRole('list', { name: 'Chats' })
  expect(await within(list).findByRole('link', { name: 'Chat 2' })).toBeTruthy()
  expect(within(list).getByRole('link', { name: 'Chat 1' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Show older chats' })).toBeNull()
})

test('the chat on the page knows its new project once it was moved', async () => {
  let where: string | null = null
  window.server
    .on('GET /projects', [project('p', { name: 'Garden' })])
    .on('GET /chats/{chat_id}', () => ({ chat: chat('1', { project_id: where }), messages: [], run_id: null }))
    .on('POST /chats/change', ({ body }) => ((where = body.project_id), null))
  const user = await window.visit('/c/1')
  await user.click(await screen.findByRole('button', { name: 'Chat' }))
  await user.click(screen.getByRole('menuitem', { name: 'Move to a project' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Garden' }))
  expect(await within(screen.getByRole('main')).findByRole('link', { name: 'Garden' })).toBeTruthy()
})

test('projects that could not be loaded are not said to be missing', async () => {
  window.server.on('GET /projects', () => refusal(500, 'internal', 'The disk is full.')).on('GET /files', [fileOut()])
  const user = await window.visit('/files')
  await user.click(screen.getByRole('button', { name: 'Menu of report.pdf' }))
  await user.click(screen.getByRole('menuitem', { name: 'Move to a project' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText('The disk is full.')).toBeTruthy()
  expect(dialog.queryByText('There is no project yet.')).toBeNull()
})
