import { act, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { ImportOut } from '../../api/schema'
import { navigate } from '../../core/router'
import { endToasts } from '../../core/toasts'
import { chat, message } from '../../testing/chats'
import { chooseFiles } from '../../testing/files'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { withWindow } from '../../testing/window'

const window = withWindow()
const saved = vi.fn()
beforeEach(() => {
  saved.mockClear()
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved(this.download, this.getAttribute('href'))
  })
  window.server.on('GET /imports', [])
})
afterEach(() => {
  act(endToasts)
  vi.restoreAllMocks()
})

const imported = (more: Partial<ImportOut> = {}): ImportOut => ({
  id: 'i1',
  source: 'chatgpt',
  file_name: 'chatgpt.zip',
  state: 'done',
  chats: 2,
  messages: 9,
  files: 0,
  memories: 0,
  skipped: 0,
  unreadable: 0,
  projects: 1,
  prompts: 0,
  skills: 0,
  error: null,
  instructions: null,
  offers: [],
  created_at: new Date().toISOString(),
  ...more,
})
const file = new File(['{}'], 'chatgpt.zip')
const row = () => screen.getByRole('list', { name: 'Imports' }).textContent

test('an export is sent, read, and then listed with what came along', async () => {
  window.server.on('POST /imports', imported({ state: 'working', chats: 0 })).on('GET /imports/{import_id}', imported({ state: 'working', chats: 1 }))
  const user = await window.visit('/settings/data')
  const button = await screen.findByRole('button', { name: 'Choose a file' })
  window.server.on('GET /imports', [imported({ state: 'working', chats: 0 })])
  await user.click(button)
  await chooseFiles(user, file)
  await act(settled)
  expect(row()).toContain('ChatGPT · Reading, 0 chats so far')
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Choose a file' }).disabled).toBe(true)
  expect(await screen.findByText('ChatGPT · Reading, 1 chat so far')).toBeTruthy()
  window.server.on('GET /imports/{import_id}', imported()).on('GET /imports', [imported()])
  expect(await screen.findByText('ChatGPT · 2 chats, 1 project · just now')).toBeTruthy()
  expect(window.server.to('GET /chats').length).toBeGreaterThan(1)
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Choose a file' }).disabled).toBe(false)
})

test('elsewhere in Podium a message says when an import is over', async () => {
  window.server.on('GET /imports', [imported({ state: 'working' })]).on('GET /imports/{import_id}', imported())
  await window.visit('/settings/data')
  await screen.findByRole('list', { name: 'Imports' })
  act(() => navigate('/settings/general'))
  expect(await screen.findByText('Import done: 2 chats.')).toBeTruthy()
})

test('a file that Podium does not take says why, and can be put away', async () => {
  window.server.on('POST /imports', () => refusal(422, 'invalid', 'This is not an export.'))
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Choose a file' }))
  await chooseFiles(user, file)
  expect(await screen.findByText('This is not an export.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Remove chatgpt.zip' }))
  expect(screen.queryByRole('list', { name: 'Imports' })).toBeNull()
})

test('what went wrong and what waits stands under the file', async () => {
  window.server.on('GET /imports', [
    imported({ memories: 3, unreadable: 1 }),
    imported({ id: 'i2', source: 'claude', state: 'failed', chats: 0, projects: 0, error: 'The file ends too early.' }),
    imported({ id: 'i3', source: 'podium', chats: 0, projects: 0 }),
  ])
  await window.visit('/settings/data')
  expect(screen.getByRole('link', { name: '3 memories' }).getAttribute('href')).toBe('/settings/memory')
  expect(row()).toContain('1 chat could not be read.')
  expect(row()).toContain('Claude · Nothing came along · just nowThe file ends too early.')
  expect(row()).toContain('Podium · Nothing new in it')
})

test('settings in the file are used only when the person says so', async () => {
  const offers = [
    { kind: 'settings' as const, id: null, name: 'instructions', change: { instructions: 'Write long letters.' } },
    { kind: 'settings' as const, id: null, name: 'about', change: { about: 'I garden.' } },
  ]
  window.server.on('GET /imports', [imported({ offers })])
  const user = await window.visit('/settings/data', someone({ instructions: 'Be brief.', about: 'I garden.' }))
  await user.click(screen.getByRole('button', { name: 'Review settings' }))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText('Takes the place of what you have there now.')).toBeTruthy()
  expect(dialog.getAllByText('In use')).toHaveLength(1)
  await user.click(dialog.getByRole('button', { name: 'Use: Your instructions for every chat' }))
  expect(window.server.to('PATCH /settings')[0]!.body).toEqual({ instructions: 'Write long letters.' })
  expect(dialog.getAllByText('In use')).toHaveLength(2)
  await user.click(dialog.getByRole('button', { name: 'Done' }))
  expect(screen.queryByRole('button', { name: 'Review settings' })).toBeNull()
})

test('removing an import takes its chats along, after a question', async () => {
  window.server.on('GET /imports', [imported()]).on('DELETE /imports/{import_id}', null)
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Menu of chatgpt.zip' }))
  await user.click(screen.getByRole('menuitem', { name: 'Remove' }))
  expect(within(screen.getByRole('dialog')).getByText(/chats that came with it are deleted for good/)).toBeTruthy()
  window.server.on('GET /imports', [])
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }))
  await act(settled)
  expect(window.server.to('DELETE /imports/{import_id}')[0]!.path).toBe('/api/imports/i1')
  expect(screen.queryByRole('list', { name: 'Imports' })).toBeNull()
})

test('everything can be taken along, and one chat as text or for another Podium', async () => {
  window.server
    .on('POST /export/key', { key: 'k9' })
    .on('GET /chats', { pinned: [], chats: [chat('c1', { title: 'Beans' })], more: false })
    .on('GET /chats/{chat_id}', { chat: chat('c1', { title: 'Beans', leaf_id: 'a1' }), messages: [message('q1', null), message('a1', 'q1')], run_id: null })
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Download' }))
  await act(settled)
  expect(saved).toHaveBeenLastCalledWith('Podium export.zip', '/api/export?key=k9')
  act(() => navigate('/c/c1'))
  await act(settled)
  await user.click(screen.getByRole('button', { name: 'Chat' }))
  await user.click(screen.getByRole('menuitem', { name: 'Download as text' }))
  await act(settled)
  expect(saved).toHaveBeenLastCalledWith('Beans', '/api/chats/c1/export?format=markdown&key=k9')
  window.server.on('POST /export/key', () => refusal(500, 'server', 'The disk is full.'))
  await user.click(screen.getByRole('button', { name: 'Chat' }))
  await user.click(screen.getByRole('menuitem', { name: 'Download for another Podium' }))
  expect(await screen.findByText('The disk is full.')).toBeTruthy()
  expect(saved).toHaveBeenCalledTimes(2)
})

test('a backup is made in a terminal, which nobody has on a server', async () => {
  const person = someone()
  await window.visit('/settings/data', { ...person, abilities: { ...person.abilities, mcp_programs: false } })
  expect(screen.queryByText('A backup of this Podium')).toBeNull()
})

test('all chats are deleted only after a yes, and this browser forgets them too', async () => {
  localStorage.setItem('podium.draft.c1', '{"text":"private"}')
  localStorage.setItem('podium.draft.new', '{"text":"for later"}')
  window.server.on('DELETE /chats', null)
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(await screen.findByRole('button', { name: 'Cancel' }))
  expect(window.server.to('DELETE /chats')).toEqual([])
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(await screen.findByRole('button', { name: 'Delete all chats' }))
  expect(await screen.findByText('All chats deleted.')).toBeTruthy()
  expect(window.server.to('DELETE /chats')).toHaveLength(1)
  expect([localStorage.getItem('podium.draft.c1'), localStorage.getItem('podium.draft.new')]).toEqual([null, '{"text":"for later"}'])
})

test('when the chats could not be deleted, it says why and forgets nothing', async () => {
  localStorage.setItem('podium.draft.c1', '{"text":"private"}')
  window.server.on('DELETE /chats', () => refusal(500, 'crash', 'Something went wrong inside Podium.'))
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Delete' }))
  await user.click(await screen.findByRole('button', { name: 'Delete all chats' }))
  expect(await screen.findByText('Something went wrong inside Podium.')).toBeTruthy()
  expect(localStorage.getItem('podium.draft.c1')).not.toBeNull()
})

test('an export that is stopped when all of it was sent already does not come in after all', async () => {
  let answer = (_import: ImportOut) => {}
  window.server.on('POST /imports', () => new Promise(resolve => (answer = resolve as typeof answer))).on('DELETE /imports/{import_id}', null)
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Choose a file' }))
  await chooseFiles(user, file)
  await act(settled)
  await user.click(screen.getByRole('button', { name: 'Stop sending chatgpt.zip' }))
  expect(screen.queryByRole('list', { name: 'Imports' })).toBeNull()
  await act(async () => {
    answer(imported({ state: 'working' }))
    await settled()
  })
  expect(window.server.to('DELETE /imports/{import_id}').map(({ path }) => path)).toEqual(['/api/imports/i1'])
})

test('what belongs to a deleted project is not said to be in use', async () => {
  const offers = [
    { kind: 'project' as const, id: 'gone', name: 'Garden', change: { instructions: 'No peat.' } },
    { kind: 'settings' as const, id: null, name: 'about', change: { about: 'I garden.' } },
  ]
  window.server.on('GET /imports', [imported({ offers })])
  const user = await window.visit('/settings/data')
  await user.click(screen.getByRole('button', { name: 'Review settings' }))
  const list = within(screen.getByRole('list', { name: 'Settings in this file' }))
  expect(list.getAllByRole('listitem')).toHaveLength(1)
  expect(list.queryByText('In use')).toBeNull()
})
