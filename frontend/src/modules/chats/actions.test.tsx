import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { beforeEach, expect, test, vi } from 'vitest'
import type { Chat, Message } from '../../api/types'
import { unseen } from '../../chat/open'
import { command } from '../../core/commands'
import { navigate } from '../../core/router'
import { endToasts } from '../../core/toasts'
import { chat, message } from '../../testing/chats'
import { fileFound } from '../../testing/files'
import { refusal, settled } from '../../testing/server'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
const MESSAGES = [message('q1', null, { parts: [words('What grows in May?')] }), message('a1', 'q1', { parts: [words('Beans **do**.')] })]

/** What the server knows. The chats in the list, and the messages of each. */
let listed: Chat[]
let messages: Message[]
beforeEach(() => {
  listed = [chat('c1', { title: 'Garden', leaf_id: 'a1' }), chat('c2', { title: 'Kitchen', leaf_id: 'a1' })]
  messages = MESSAGES
  window.server
    .on('GET /chats', () => ({ pinned: listed.filter(one => one.pinned_at), chats: listed.filter(one => !one.pinned_at), more: false }))
    .on('GET /chats/{chat_id}', ({ path }) => ({ chat: listed.find(({ id }) => path.endsWith(id)) ?? chat('new'), messages, run_id: null }))
})

const sidebar = () => within(screen.getByRole('navigation', { name: 'Podium' }))
const row = (name: string) => sidebar().queryByRole('link', { name })
const button = (name: string) => screen.getByRole('button', { name })
const box = () => screen.findByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
async function choose(user: UserEvent, title: string, entry: string): Promise<void> {
  await user.click(sidebar().getByRole('button', { name: `Menu of ${title}` }))
  await user.click(screen.getByRole('menuitem', { name: entry }))
  await act(settled)
}
async function runCommand(id: string): Promise<void> {
  await act(async () => {
    command(id)!.run()
    await settled()
  })
}

test('a chat gets the name that was typed, in the list and on the server', async () => {
  window.server.on('PATCH /chats/{chat_id}', ({ body }) => (listed = [{ ...listed[0]!, ...body }, listed[1]!])[0]!)
  const user = await window.visit('/files')
  await choose(user, 'Garden', 'Rename')
  const field = screen.getByLabelText<HTMLInputElement>('Name')
  expect(field.value).toBe('Garden')
  await user.clear(field)
  await user.type(field, 'Beans{Enter}')
  await act(settled)
  expect(window.server.to('PATCH /chats/{chat_id}').map(({ path, body }) => [path, body])).toEqual([['/api/chats/c1', { title: 'Beans' }]])
  expect([row('Beans') !== null, row('Garden')]).toEqual([true, null])
})

test('a name that stays the same is not sent', async () => {
  const user = await window.visit('/files')
  await choose(user, 'Garden', 'Rename')
  await user.keyboard('{Enter}')
  await act(settled)
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(window.server.to('PATCH /chats/{chat_id}')).toEqual([])
})

test('a pinned chat stands above the others, and can be unpinned again', async () => {
  window.server.on('PATCH /chats/{chat_id}', ({ body }) => {
    listed = [listed[0]!, { ...listed[1]!, pinned_at: body.pinned ? '2026-12-24T10:00:00Z' : null }]
    return listed[1]!
  })
  const user = await window.visit('/files')
  await choose(user, 'Kitchen', 'Pin')
  expect(within(screen.getByRole('region', { name: 'Pinned' })).getByRole('link').textContent).toBe('Kitchen')
  await choose(user, 'Kitchen', 'Unpin')
  expect(screen.queryByRole('region', { name: 'Pinned' })).toBeNull()
  expect(window.server.to('PATCH /chats/{chat_id}').map(({ body }) => body)).toEqual([{ pinned: true }, { pinned: false }])
})

test('a change that the server refuses is told, and the list stays as it was', async () => {
  window.server.on('PATCH /chats/{chat_id}', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/files')
  await choose(user, 'Garden', 'Pin')
  expect(screen.getByText('The disk is full.')).toBeTruthy()
  expect(screen.queryByRole('region', { name: 'Pinned' })).toBeNull()
})

test('archiving the chat on the page leads to a new one, and archiving another one does not', async () => {
  window.server.on('POST /chats/change', null)
  const user = await window.visit('/c/c1')
  await choose(user, 'Kitchen', 'Archive')
  expect(location.pathname).toBe('/c/c1')
  await choose(user, 'Garden', 'Archive')
  expect(location.pathname).toBe('/')
  expect(window.server.to('POST /chats/change').map(({ body }) => body)).toEqual([
    { ids: ['c2'], archived: true },
    { ids: ['c1'], archived: true },
  ])
})

test('a chat that could not be archived stays open, and nothing says that it was archived', async () => {
  window.server.on('POST /chats/change', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/c/c1')
  await choose(user, 'Garden', 'Archive')
  expect(screen.getByText('The disk is full.')).toBeTruthy()
  expect(screen.queryByText('1 chat archived.')).toBeNull()
  expect(location.pathname).toBe('/c/c1')
})

test('the chat on the page is left when it is deleted, and nothing of it stays in this browser', async () => {
  window.server.on('POST /chats/delete', () => ((listed = [listed[1]!]), null))
  const user = await window.visit('/c/c1')
  await user.type(await box(), 'Half a thought')
  await choose(user, 'Garden', 'Delete')
  expect(location.pathname).toBe('/')
  expect([row('Garden'), localStorage.getItem('podium.draft.c1') !== null]).toEqual([null, true])
  await act(async () => {
    endToasts()
    await settled()
  })
  expect(window.server.to('POST /chats/delete').map(({ body }) => body)).toEqual([{ ids: ['c1'] }])
  expect(localStorage.getItem('podium.draft.c1')).toBeNull()
})

test('a chat that could not be deleted comes back, with the reason', async () => {
  window.server.on('POST /chats/delete', () => refusal(500, 'internal', 'The disk is full.'))
  const user = await window.visit('/files')
  await choose(user, 'Garden', 'Delete')
  expect(row('Garden')).toBeNull()
  await user.click(button('Close'))
  await act(settled)
  expect(screen.getByText('The disk is full.')).toBeTruthy()
  expect(row('Garden')).toBeTruthy()
})

test('the files of all chats are looked up again when one of the chats gets another name or is deleted', async () => {
  window.server
    .on('GET /files/all', () => ({ files: listed.map(({ id, title }) => fileFound({ id: `file of ${id}`, chat_id: id, place: title })), more: false }))
    .on('PATCH /chats/{chat_id}', ({ body }) => (listed = [{ ...listed[0]!, ...body }, listed[1]!])[0]!)
    .on('POST /chats/delete', () => ((listed = [listed[1]!]), null))
  const user = await window.visit('/files')
  await user.click(screen.getByRole('radio', { name: 'From chats' }))
  const places = () => within(screen.getByRole('list', { name: 'Files' })).getAllByRole('link').map(({ textContent }) => textContent)
  await waitFor(() => expect(places()).toEqual(['Garden', 'Kitchen']))
  await choose(user, 'Garden', 'Rename')
  await user.keyboard('{Control>}a{/Control}Beans{Enter}')
  await act(settled)
  expect(places()).toEqual(['Beans', 'Kitchen'])
  await choose(user, 'Beans', 'Delete')
  await act(async () => {
    endToasts()
    await settled()
  })
  expect(places()).toEqual(['Kitchen'])
})

test('a chat opens in a new window that knows nothing of this one', async () => {
  const open = vi.spyOn(globalThis, 'open').mockReturnValue(null)
  const user = await window.visit('/files')
  await choose(user, 'Garden', 'Open in a new window')
  expect(open.mock.calls).toEqual([['/c/c1', '_blank', 'noopener']])
  expect(location.pathname).toBe('/files')
})

test('a right click on a chat brings up its menu instead of the one of the browser', async () => {
  const user = await window.visit('/files')
  expect(fireEvent.contextMenu(row('Garden')!)).toBe(false)
  expect(screen.getAllByRole('menuitem').map(entry => entry.textContent)).toEqual(expect.arrayContaining(['Rename', 'Archive', 'Delete']))
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('menu')).toBeNull()
  expect(location.pathname).toBe('/files')
})

test('a reply nobody has seen is marked until its chat is opened', async () => {
  unseen.set(['c1'])
  const user = await window.visit('/files')
  const mark = () => sidebar().queryByRole('img', { name: 'New reply' })
  expect(mark()!.closest('a')!.textContent).toBe('Garden')
  await user.click(mark()!)
  await waitFor(() => expect(mark()).toBeNull())
  expect(unseen.get()).toEqual([])
})

test('a chat goes on from one of its messages in a new chat', async () => {
  window.server.on('POST /chats/{chat_id}/copy', () => ((listed = [chat('c3', { title: 'Garden', leaf_id: 'q1' }), ...listed]), listed[0]!))
  const user = await window.visit('/c/c1')
  const [question] = await screen.findAllByRole('article')
  await user.click(within(question!).getByRole('button', { name: 'More' }))
  await user.click(screen.getByRole('menuitem', { name: 'Continue from here in a new chat' }))
  await act(settled)
  expect(window.server.to('POST /chats/{chat_id}/copy').map(({ path, body }) => [path, body])).toEqual([['/api/chats/c1/copy', { message_id: 'q1' }]])
  expect(location.pathname).toBe('/c/c3')
})

test('when a chat cannot be continued elsewhere, the page stays and says why', async () => {
  window.server.on('POST /chats/{chat_id}/copy', () => refusal(404, 'not_found', 'This message is gone.'))
  const user = await window.visit('/c/c1')
  await user.click(within((await screen.findAllByRole('article'))[1]!).getByRole('button', { name: 'More' }))
  await user.click(screen.getByRole('menuitem', { name: 'Continue from here in a new chat' }))
  await act(settled)
  expect(screen.getByText('This message is gone.')).toBeTruthy()
  expect(location.pathname).toBe('/c/c1')
})

test('a message is copied as it was written, and a tick says so', async () => {
  const user = await window.visit('/c/c1')
  const reply = within((await screen.findAllByRole('article'))[1]!)
  await user.click(reply.getByRole('button', { name: 'Copy' }))
  expect(await reply.findByRole('button', { name: 'Done' })).toBeTruthy()
  expect(await navigator.clipboard.readText()).toBe('Beans **do**.')
})

test('a reply with a tool in the middle is copied as separate paragraphs, the way it is shown', async () => {
  const step = { type: 'tool', id: 't1', name: 'x', title: 'Looking', input: {}, status: 'done', step: 0, files: [], sources: [] } as unknown as Message['parts'][number]
  messages = [MESSAGES[0]!, message('a1', 'q1', { parts: [words('I look it up.'), step, words('# Beans\nLate in May.')] })]
  await window.visit('/c/c1')
  await screen.findAllByRole('article')
  await runCommand('copyLast')
  expect(await navigator.clipboard.readText()).toBe('I look it up.\n\n# Beans\nLate in May.')
})

test('the last reply is copied from anywhere, also when a question stands after it', async () => {
  messages = [...MESSAGES, message('q2', 'a1')]
  listed = [chat('c1', { leaf_id: 'q2' })]
  await window.visit('/c/c1')
  await screen.findAllByRole('article')
  await runCommand('copyLast')
  expect(await navigator.clipboard.readText()).toBe('Beans **do**.')
  expect(screen.getByText('Reply copied.')).toBeTruthy()
})

test('nothing is said to be copied in a chat without a reply', async () => {
  await window.visit('/')
  await navigator.clipboard.writeText('before')
  await runCommand('copyLast')
  expect(await navigator.clipboard.readText()).toBe('before')
  expect(screen.queryByText('Reply copied.')).toBeNull()
})

test('a temporary chat begins from any page, and the next new chat is an ordinary one', async () => {
  await window.visit('/files')
  await runCommand('temporaryChat')
  expect(location.pathname).toBe('/')
  expect(await screen.findByRole('heading', { name: 'Temporary chat' })).toBeTruthy()
  await runCommand('newChat')
  expect(screen.queryByRole('heading', { name: 'Temporary chat' })).toBeNull()
  expect(document.activeElement).toBe(await box())
})

test('what the menu of a chat offers can be done with the chat on the page from the search window', async () => {
  window.server
    .on('GET /search', { chats: [], messages: [] })
    .on('PATCH /chats/{chat_id}', ({ body }) => (listed = [{ ...listed[0]!, ...body }, listed[1]!])[0]!)
  const user = await window.visit('/c/c1')
  await screen.findAllByRole('article')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('rename')
  await user.click(await screen.findByRole('option', { name: 'Rename this chat' }))
  await user.keyboard('{Control>}a{/Control}Beans{Enter}')
  await act(settled)
  expect(row('Beans')).toBeTruthy()
  await runCommand('pinChat')
  expect(window.server.to('PATCH /chats/{chat_id}').map(({ body }) => body)).toEqual([{ title: 'Beans' }, { pinned: true }])
})

test('the chat on the page is archived, deleted, moved or downloaded by a command of its own', async () => {
  window.server.on('POST /chats/change', null).on('POST /export/key', { key: 'k' })
  const saved = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  const user = await window.visit('/c/c1')
  await screen.findAllByRole('article')
  await runCommand('downloadChat')
  expect(saved.mock.contexts.map(link => (link as HTMLAnchorElement).getAttribute('href'))).toEqual(['/api/chats/c1/export?format=markdown&key=k'])
  await runCommand('moveChat')
  expect(screen.getByRole('dialog', { name: 'Move to a project' })).toBeTruthy()
  await user.click(button('Cancel'))
  await runCommand('archiveChat')
  expect(window.server.to('POST /chats/change').map(({ body }) => body)).toEqual([{ ids: ['c1'], archived: true }])
  expect(location.pathname).toBe('/')
  await user.click(row('Kitchen')!)
  await screen.findAllByRole('article')
  await runCommand('deleteChat')
  expect([location.pathname, row('Kitchen')]).toEqual(['/', null])
})

test('the last reply is tried again from the keyboard, but not while there is none', async () => {
  const talk = new Talk(window.server)
  await window.visit('/c/c1')
  await screen.findAllByRole('article')
  await runCommand('tryAgain')
  expect(talk.asked).toMatchObject({ chat_id: 'c1', parent_id: 'q1', message: null })
  expect(command('tryAgain')!.when!()).toBe(false) // it is being written
})

test('commands for the chat on the page are not offered where there is none, or nothing was said yet', async () => {
  const all = ['renameChat', 'pinChat', 'archiveChat', 'deleteChat', 'moveChat', 'downloadChat', 'tryAgain']
  const offered = () => all.filter(id => command(id)!.when!())
  const user = await window.visit('/')
  expect(offered()).toEqual([])
  await user.click(row('Garden')!)
  await screen.findAllByRole('article')
  expect(offered()).toEqual(all)
  act(() => navigate('/files'))
  expect(offered()).toEqual([])
})

test('a temporary chat has no commands of its own either, because nothing would show that it was archived or pinned', async () => {
  listed[0] = chat('c1', { leaf_id: 'a1', temporary: true })
  await window.visit('/c/c1')
  await screen.findAllByRole('article')
  expect(screen.queryByRole('button', { name: 'Chat' })).toBeNull()
  const all = ['renameChat', 'pinChat', 'archiveChat', 'deleteChat', 'moveChat', 'downloadChat']
  expect(all.filter(id => command(id)!.when!())).toEqual([])
})

test('an archived chat is not archived once more', async () => {
  listed = [chat('c1', { leaf_id: 'a1', archived_at: '2026-12-24T10:00:00Z' })]
  await window.visit('/c/c1')
  await screen.findAllByRole('article')
  expect([command('archiveChat')!.when!(), command('deleteChat')!.when!()]).toEqual([false, true])
})
