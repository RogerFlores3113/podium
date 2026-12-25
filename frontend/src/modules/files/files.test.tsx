import { act, fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { changed } from '../../api/data'
import type { FileFound, FileOut } from '../../api/schema'
import type { Project } from '../../api/types'
import { panel } from '../../core/layout'
import { endToasts } from '../../core/toasts'
import { chooseFiles, fileFound, fileOut, transfer } from '../../testing/files'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { withWindow } from '../../testing/window'
import { useFiles } from './everywhere'

const window = withWindow()
afterEach(() => act(() => panel.set(null)))

const project: Project = {
  id: 'p1',
  name: 'Garden',
  instructions: '',
  pinned_at: null,
  chats: 0,
  files: 0,
  created_at: '2026-12-24T10:00:00Z',
  updated_at: '2026-12-24T10:00:00Z',
} as Project
const text = (name: string) => new File(['Tea'], name, { type: 'text/plain' })
const rows = () => screen.getAllByRole('listitem').map(row => row.querySelector('.row-words')!.textContent)

test('files are chosen, listed on their way, and there when Podium has them', async () => {
  let answer = (_file: FileOut) => {}
  window.server.on('POST /files', () => new Promise(resolve => (answer = resolve as typeof answer)))
  const user = await window.visit('/files')
  expect(screen.getByText('Every chat can look things up in the files you keep here.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Add files' }))
  await chooseFiles(user, text('tea.txt'))
  await act(settled)
  expect(rows()).toEqual(['tea.txtReading…'])
  window.server.on('GET /files', [fileOut({ name: 'tea.txt', kind: 'text', page_count: null })])
  await act(async () => {
    answer(fileOut())
    await settled()
  })
  expect(rows()).toEqual([expect.stringMatching(/^tea\.txtTXT · 340 KB · /)])
  expect(window.server.to('POST /files')[0]!.body).not.toHaveProperty('project_id')
})

test('files can be dropped on the page, and one that is refused can be put away', async () => {
  window.server.on('POST /files', () => refusal(415, 'unreadable', 'Podium cannot read this.'))
  const user = await window.visit('/files')
  const place = screen.getByRole('heading', { name: 'Files' })
  const dropped = { dataTransfer: transfer({ files: [text('odd.bin')] }) }
  fireEvent.dragOver(place, dropped)
  expect(screen.getByText('Drop them here')).toBeTruthy()
  fireEvent.drop(place, dropped)
  await act(settled)
  expect(screen.queryByText('Drop them here')).toBeNull()
  expect(rows()).toEqual(['odd.binPodium cannot read this.'])
  await user.click(screen.getByRole('button', { name: 'Remove odd.bin' }))
  expect(screen.queryByText('odd.bin')).toBeNull()
})

test('a file gets another name, moves to a project, and can be deleted with time to think again', async () => {
  window.server
    .on('GET /files', [fileOut()])
    .on('GET /projects', [project])
    .on('PATCH /files/{file_id}', ({ body }) => fileOut(body))
    .on('DELETE /files/{file_id}', null)
  const user = await window.visit('/files')
  const menu = () => user.click(screen.getByRole('button', { name: 'Menu of report.pdf' }))
  await menu()
  await user.click(screen.getByRole('menuitem', { name: 'Rename' }))
  await user.clear(screen.getByLabelText('Name'))
  await user.type(screen.getByLabelText('Name'), 'plan.pdf{Enter}')
  expect(window.server.to('PATCH /files/{file_id}')[0]!.body).toEqual({ name: 'plan.pdf' })
  await menu()
  await user.click(screen.getByRole('menuitem', { name: 'Move to a project' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Garden' }))
  expect(window.server.to('PATCH /files/{file_id}')[1]!.body).toEqual({ project_id: 'p1' })
  await menu()
  await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
  expect(screen.queryByRole('button', { name: 'report.pdf' })).toBeNull()
  expect(window.server.to('DELETE /files/{file_id}')).toEqual([])
  await user.click(screen.getByRole('button', { name: 'Undo' }))
  expect(screen.getByRole('button', { name: 'report.pdf' })).toBeTruthy()
  await menu()
  await user.click(screen.getByRole('menuitem', { name: 'Delete' }))
  await act(async () => {
    endToasts()
    await settled()
  })
  expect(window.server.to('DELETE /files/{file_id}')).toHaveLength(1)
})

test('a new name without an ending keeps the one the file has, because programs go by it', async () => {
  window.server.on('GET /files', [fileOut()]).on('PATCH /files/{file_id}', ({ body }) => fileOut(body))
  const user = await window.visit('/files')
  await user.click(screen.getByRole('button', { name: 'Menu of report.pdf' }))
  await user.click(screen.getByRole('menuitem', { name: 'Rename' }))
  await user.clear(screen.getByLabelText('Name'))
  await user.type(screen.getByLabelText('Name'), 'Plan for May{Enter}')
  expect(window.server.to('PATCH /files/{file_id}')[0]!.body).toEqual({ name: 'Plan for May.pdf' })
})

test('a project has files of its own', async () => {
  window.server.on('GET /projects', [project]).on('GET /files', ({ path }) => (path.includes('project_id=p1') ? [fileOut({ project_id: 'p1' })] : []))
  window.server.on('POST /files', fileOut()).on('PATCH /files/{file_id}', fileOut())
  const user = await window.visit('/projects/p1')
  expect(await screen.findByRole('button', { name: 'report.pdf' })).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Add files' }))
  await chooseFiles(user, text('seeds.txt'))
  await act(settled)
  expect(window.server.to('POST /files')[0]!.body.project_id).toBe('p1')
  await user.click(screen.getByRole('button', { name: 'Menu of report.pdf' }))
  await user.click(screen.getByRole('menuitem', { name: 'Move to Files, for every chat' }))
  expect(window.server.to('PATCH /files/{file_id}')[0]!.body).toEqual({ project_id: null })
})

test('many files can be searched by their names', async () => {
  const names = ['Plan for May.pdf', ...Array.from({ length: 12 }, (_, index) => `photo ${index}.png`)]
  window.server.on('GET /files', names.map(name => fileOut({ id: name, name })))
  const user = await window.visit('/files')
  const field = await screen.findByRole('textbox', { name: 'Search files' })
  await user.type(field, ' may')
  expect(rows()).toHaveLength(1)
  expect(screen.getByRole('button', { name: 'Plan for May.pdf' })).toBeTruthy()
  await user.type(field, 'or')
  expect(screen.getByText('No file is called that.')).toBeTruthy()
})

test('a few files need no search', async () => {
  window.server.on('GET /files', [fileOut()])
  await window.visit('/files')
  expect(await screen.findByRole('button', { name: 'report.pdf' })).toBeTruthy()
  expect(screen.queryByRole('textbox', { name: 'Search files' })).toBeNull()
})

test('the state of a file stands under its name', async () => {
  window.server.on('GET /files', [
    fileOut({ id: 'a', name: 'new.pdf', status: 'processing' }),
    fileOut({ id: 'b', name: 'locked.pdf', status: 'error', error: 'This PDF is locked with a password.' }),
  ])
  await window.visit('/files')
  expect(rows()[0]).toMatch(/Podium is reading it$/)
  expect(rows()[1]).toMatch(/This PDF is locked with a password\.$/)
})

test('a PDF opens beside the page, as pages or as the text that models read', async () => {
  window.server
    .on('GET /files', [fileOut()])
    .on('GET /files/{file_id}', fileOut())
    .on('GET /files/{file_id}/text', { text: 'Seeds\fWater', pages: ['Seeds', 'Water'] })
  const user = await window.visit('/files')
  await user.click(screen.getByRole('button', { name: 'report.pdf' }))
  const beside = await screen.findByRole('complementary', { name: 'report.pdf' })
  expect((await within(beside).findByTitle<HTMLIFrameElement>('report.pdf')).src).toContain('/api/files/f1/content?key=')
  await user.click(within(beside).getByRole('radio', { name: 'Text' }))
  expect((await within(beside).findByText(/Seeds/)).textContent).toBe('Page 1\n\nSeeds\n\n\nPage 2\n\nWater')
  await user.click(within(beside).getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('complementary', { name: 'report.pdf' })).toBeNull()
})

test('Markdown is shown the way it is meant, and a very long text only in part', async () => {
  const notes = fileOut({ id: 'f2', name: 'notes.md', mime: 'text/markdown', kind: 'text', page_count: null })
  window.server.on('GET /files/{file_id}', notes).on('GET /files/{file_id}/text', { text: `# Tea\n\n${'Leaf '.repeat(50_000)}`, pages: null })
  await window.visit('/')
  act(() => panel.set({ id: 'file', value: 'f2' }))
  expect(await screen.findByRole('heading', { name: 'Tea' })).toBeTruthy()
  expect(screen.getByText('Only the beginning is shown. Download the file to see all of it.')).toBeTruthy()
})

test('a CSV file is a table beside the chat, and the text that models read on demand', async () => {
  const prices = fileOut({ name: 'prices.csv', mime: 'text/csv', kind: 'text', page_count: null })
  window.server.on('GET /files/{file_id}', prices).on('GET /files/{file_id}/text', { text: 'seed,price\nbeans,"1,50"\npeas,\n', pages: null })
  const user = await window.visit('/')
  act(() => panel.set({ id: 'file', value: 'f1' }))
  const table = await screen.findByRole('table')
  expect(within(table).getAllByRole('row').map(row => row.textContent)).toEqual(['seedprice', 'beans1,50', 'peas'])
  expect(within(table).getAllByRole('columnheader').map(head => head.className)).toEqual(['', 'number'])
  await user.click(screen.getByRole('radio', { name: 'Text' }))
  expect(screen.queryByRole('table')).toBeNull()
  expect(await screen.findByText(/beans,"1,50"/)).toBeTruthy()
})

test('a workbook shows its sheets below each other, and of a long one only whole rows', async () => {
  const garden = fileOut({ name: 'garden.xlsx', mime: 'application/xlsx', kind: 'other', page_count: null })
  const written = `# Seeds\nname\trow\nbeans\t2\n\n# Water\nday\tlitres\n${'Monday\t123456\n'.repeat(20_000)}`
  window.server.on('GET /files/{file_id}', garden).on('GET /files/{file_id}/text', { text: written, pages: null })
  await window.visit('/')
  act(() => panel.set({ id: 'file', value: 'f1' }))
  expect(await screen.findByRole('heading', { name: 'Seeds' })).toBeTruthy()
  const water = screen.getByRole('table', { name: 'Water' })
  expect(new Set([...water.querySelectorAll('tbody tr')].map(row => row.textContent))).toEqual(new Set(['Monday123456']))
  expect(water.querySelectorAll('td').length).toBeLessThan(20_000)
  expect(screen.getByText('Only the beginning is shown. Download the file to see all of it.')).toBeTruthy()
})

test('a page and a drawing are shown from the file itself, shut off from everything else', async () => {
  const kinds: Record<string, Partial<FileOut>> = { page: { name: 'page.html', mime: 'text/html' }, plan: { name: 'plan.svg', mime: 'image/svg+xml' } }
  window.server
    .on('GET /files/{file_id}', ({ path }) => fileOut({ id: path.split('/').at(-1)!, kind: 'text', page_count: null, ...kinds[path.split('/').at(-1)!] }))
    .on('GET /files/{file_id}/content', ({ path }) => new Response(path.includes('page') ? '<p>Beds</p>' : '<svg id="plan"/>'))
  await window.visit('/')
  for (const [id, name, source] of [['page', 'page.html', '<p>Beds</p>'], ['plan', 'plan.svg', '<svg id="plan"/>']] as const) {
    act(() => panel.set({ id: 'file', value: id }))
    const frame = await screen.findByTitle<HTMLIFrameElement>(name)
    expect(frame.getAttribute('sandbox')).toBe('allow-scripts allow-forms')
    const sent = (frame.contentWindow!.postMessage = vi.fn())
    act(() => void globalThis.dispatchEvent(new MessageEvent('message', { data: { ready: true }, source: frame.contentWindow })))
    expect(sent.mock.calls[0]![0].html).toContain(source)
  }
})

test('a picture beside the page has the same buttons as in a chat, and other files are only downloaded', async () => {
  const cat = fileOut({ id: 'f2', kind: 'image', name: 'cat.png' })
  window.server.on('GET /files', [cat, fileOut({ name: 'notes.txt' })]).on('GET /files/{file_id}', ({ path }) => (path.endsWith('f2') ? cat : fileOut({ name: 'notes.txt' })))
  const user = await window.visit('/files')
  await user.click(screen.getByRole('button', { name: 'cat.png' }))
  const buttons = async () => within(await screen.findByRole('complementary')).getAllByRole('button').map(button => button.getAttribute('aria-label'))
  await screen.findByRole('img', { name: 'cat.png' })
  expect(await buttons()).toEqual(['Copy', 'Download', 'Close'])
  await user.click(screen.getByRole('button', { name: 'notes.txt' }))
  await screen.findByRole('complementary', { name: 'notes.txt' })
  expect(await buttons()).toEqual(['Download', 'Close'])
})

test('files that cannot be shown, are gone, or are still being read say so', async () => {
  window.server.on('GET /files/{file_id}', ({ path }) => {
    if (path.endsWith('gone')) return refusal(404, 'not_found', 'This file does not exist any more.')
    if (path.endsWith('new')) return fileOut({ id: 'new', status: 'processing', kind: 'other', name: 'a.docx' })
    return fileOut({ id: 'zip', name: 'a.zip', kind: 'other', mime: 'application/zip', tokens: null, page_count: null })
  })
  await window.visit('/')
  act(() => panel.set({ id: 'file', value: 'gone' }))
  expect(await screen.findByText('This file does not exist any more.')).toBeTruthy()
  act(() => panel.set({ id: 'file', value: 'new' }))
  expect(await screen.findByText('Podium is reading this file…')).toBeTruthy()
  act(() => panel.set({ id: 'file', value: 'zip' }))
  expect(await screen.findByText('Podium cannot show this kind of file. Download it to open it.')).toBeTruthy()
})

test('files go into the message from the menu, by pasting and by dropping', async () => {
  window.server.on('POST /files', ({ body }) => fileOut({ id: (body.file as File).name, name: (body.file as File).name })).on('DELETE /files/{file_id}', null)
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  await user.click(screen.getByRole('menuitem', { name: 'Add photos and files' }))
  await chooseFiles(user, text('one.txt'))
  const field = screen.getByRole('textbox', { name: 'Message' })
  fireEvent.paste(field, { clipboardData: transfer({ files: [text('two.txt')] }) })
  fireEvent.drop(field, { dataTransfer: transfer({ files: [text('three.txt')] }) })
  await act(settled)
  const pieces = within(screen.getByRole('list', { name: 'Goes along with the message' }))
  expect(pieces.getAllByRole('listitem').map(piece => piece.textContent)).toEqual(['one.txt340 KB', 'two.txt340 KB', 'three.txt340 KB'])
  await user.click(pieces.getByRole('button', { name: 'Remove two.txt' }))
  expect(window.server.to('DELETE /files/{file_id}')[0]!.path).toBe('/api/files/two.txt?unsent=true')
  window.server.on('GET /files/{file_id}', fileOut({ name: 'one.txt' }))
  await user.click(pieces.getByRole('button', { name: 'one.txt' }))
  expect(await screen.findByRole('complementary', { name: 'one.txt' })).toBeTruthy()
})

/** A server that finds files in all places by their names. */
function withFiles(...files: FileFound[]): void {
  window.server.on('GET /files/all', ({ path }) => {
    const asked = new URL(path, 'http://podium').searchParams
    const found = files.filter(({ name, chat_id }) => name.toLowerCase().includes(asked.get('text')!) && (chat_id || asked.get('in_chats') !== 'true'))
    const limit = Number(asked.get('limit') ?? 50)
    return { files: found.slice(0, limit), more: found.length > limit }
  })
}

test('the search window finds the files of every chat by name', async () => {
  withFiles(fileFound(), fileFound({ id: 'f2', name: 'plan.pdf' }))
  window.server.on('GET /search', { chats: [], messages: [] }).on('GET /files/{file_id}', fileOut())
  const user = await window.visit('/')
  await user.keyboard('{Control>}k{/Control}')
  await user.keyboard('repo')
  await user.click(await screen.findByRole('option', { name: /^report\.pdf.*Garden/ }))
  expect(panel.get()).toEqual({ id: 'file', value: 'f1' })
})

test('a file from an earlier chat goes into the message, found by typing', async () => {
  withFiles(fileFound({ id: 'f1' }), fileFound({ id: 'f2', name: 'beans.csv', chat_id: null, place: null }))
  window.server.on('POST /files/{file_id}/use', ({ path }) => fileOut({ id: path.split('/')[3], name: 'beans.csv' }))
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  await user.click(screen.getByRole('menuitem', { name: 'Add an earlier file' }))
  const chooser = within(await screen.findByRole('dialog', { name: 'Earlier files' }))
  expect(chooser.getAllByRole('option').map(option => option.textContent)).toEqual([expect.stringMatching(/report\.pdf.*Garden/), expect.stringMatching(/beans\.csv.*Files/)])
  await user.keyboard('bea')
  expect(chooser.getAllByRole('option')).toHaveLength(1)
  await user.keyboard('{Enter}')
  await act(() => new Promise(resolve => setTimeout(resolve)))
  await act(settled)
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(within(screen.getByRole('list', { name: 'Goes along with the message' })).getByRole('listitem').textContent).toBe('beans.csv340 KB')
  expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Message' }))
})

test('earlier files that are not there, or could not be asked for, are not a blank window', async () => {
  withFiles()
  const user = await window.visit('/')
  const open = async () => {
    await user.click(screen.getByRole('button', { name: 'Add' }))
    await user.click(screen.getByRole('menuitem', { name: 'Add an earlier file' }))
    return within(await screen.findByRole('dialog', { name: 'Earlier files' }))
  }
  expect((await open()).getByText('No file yet.')).toBeTruthy()
  window.server.on('GET /files/all', () => refusal(500, 'internal', 'The disk is full.'))
  await user.keyboard('x')
  expect(await screen.findByText('The disk is full.')).toBeTruthy()
})

test('the files of all chats have a page, with the way to each chat', async () => {
  withFiles(...Array.from({ length: 51 }, (_, index) => fileFound({ id: `f${index}`, name: `chart-${index}.png`, kind: 'image' })), fileFound({ id: 'k', name: 'kept.pdf', chat_id: null }))
  const user = await window.visit('/files')
  await user.click(screen.getByRole('radio', { name: 'From chats' }))
  await screen.findByRole('button', { name: 'chart-0.png' })
  expect(rows()).toHaveLength(50)
  expect(screen.getAllByRole('link', { name: 'Garden' })[0]!.getAttribute('href')).toBe('/c/c1')
  await user.click(screen.getByRole('button', { name: 'Show more' }))
  expect(rows()).toHaveLength(51)
  expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull()
  await user.type(screen.getByRole('textbox', { name: 'Search files' }), 'chart-7')
  expect(rows()).toHaveLength(1)
  await user.click(screen.getByRole('button', { name: 'Menu of chart-7.png' }))
  expect(screen.getByRole('menuitem', { name: 'Move to Files, for every chat' })).toBeTruthy()
})

test('while the server looks for a name, nothing says that there is no such file', async () => {
  let answer = (_page: object) => {}
  withFiles(fileFound({ id: 'f1' }))
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  await user.click(screen.getByRole('menuitem', { name: 'Add an earlier file' }))
  const chooser = within(await screen.findByRole('dialog', { name: 'Earlier files' }))
  expect(chooser.getAllByRole('option')).toHaveLength(1)
  window.server.on('GET /files/all', () => new Promise(resolve => (answer = resolve)))
  await user.keyboard('old')
  expect(chooser.queryByText('No file is called that.')).toBeNull()
  expect(chooser.getByRole('listbox').getAttribute('aria-busy')).toBe('true')
  await act(async () => {
    answer({ files: [fileFound({ id: 'f2', name: 'old plan.pdf' })], more: false })
    await settled()
  })
  expect(chooser.getByRole('option').textContent).toContain('old plan.pdf')
})

test('what the server finds is shown, also where it knows more about letters than the browser', async () => {
  window.server.on('GET /files/all', { files: [fileFound({ name: 'Stra\u00dfenplan.pdf' })], more: false })
  const user = await window.visit('/files')
  await user.click(screen.getByRole('radio', { name: 'From chats' }))
  await user.type(await screen.findByRole('textbox', { name: 'Search files' }), 'STRASSE')
  await act(settled)
  expect(rows()).toHaveLength(1)
  await user.type(screen.getByRole('textbox', { name: 'Search files' }), 'x'.repeat(250))
  await act(settled)
  const asked = window.server.to('GET /files/all').map(({ path }) => new URL(path, 'http://podium').searchParams.get('text')!.length)
  expect(Math.max(...asked)).toBe(200) // the server takes no more, and no name is longer
})

test('a search and more files that the server does not give are told, and can be asked for again', async () => {
  withFiles(...Array.from({ length: 60 }, (_, index) => fileFound({ id: `f${index}`, name: `chart-${index}.png` })))
  const user = await window.visit('/files')
  await user.click(screen.getByRole('radio', { name: 'From chats' }))
  const more = await screen.findByRole('button', { name: 'Show more' })
  window.server.on('GET /files/all', () => refusal(500, 'internal', 'The disk is full.'))
  await user.click(more)
  expect((await screen.findByRole('alert')).textContent).toContain('The disk is full.')
  expect(rows()).toHaveLength(50)
  await user.type(screen.getByRole('textbox', { name: 'Search files' }), 'old')
  await act(settled)
  expect([screen.queryByText('No file is called that.'), screen.queryByRole('alert') !== null]).toEqual([null, true])
  withFiles(fileFound({ name: 'old plan.pdf' }))
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('button', { name: 'old plan.pdf' })).toBeTruthy()
  expect(screen.queryByRole('alert')).toBeNull()
})

test('where the server gives no more files at once, a search is the way to the others', async () => {
  withFiles(...Array.from({ length: 1100 }, (_, index) => fileFound({ id: `f${index}`, name: `chart-${index}.png` })))
  const { result } = renderHook(() => useFiles('', true))
  await act(settled)
  for (let page = 2; page <= 20; page++) {
    act(() => result.current.more!())
    await act(settled)
  }
  expect(result.current.files).toHaveLength(1000)
  expect([result.current.hasMore, result.current.more]).toEqual([true, null])
})

test('a file of a chat that is still being read is looked at again until it was read', async () => {
  window.server.on('GET /files/all', { files: [fileFound({ status: 'processing' })], more: false })
  const user = await window.visit('/files')
  await user.click(screen.getByRole('radio', { name: 'From chats' }))
  await screen.findByText(/Podium is reading it/)
  window.server.on('GET /files/all', { files: [fileFound()], more: false })
  await waitFor(() => expect(screen.queryByText(/Podium is reading it/)).toBeNull())
})

test('files that are added while those of chats are shown go where the page then looks', async () => {
  withFiles()
  window.server.on('POST /files', fileOut())
  const user = await window.visit('/files')
  await user.click(screen.getByRole('radio', { name: 'From chats' }))
  expect(await screen.findByText('What you attach in chats, and what models make there, is listed here.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Add files' }))
  await chooseFiles(user, text('seeds.txt'))
  await act(settled)
  expect(screen.getByRole<HTMLInputElement>('radio', { name: 'For every chat' }).checked).toBe(true)
})

test('without the module nothing takes files, and a stray one does not replace the page', async () => {
  await window.visit('/', someone({ ui: { off: ['files'] } }))
  expect(screen.queryByRole('link', { name: 'Files' })).toBeNull()
  expect(fireEvent.drop(screen.getByRole('textbox', { name: 'Message' }), { dataTransfer: transfer({ files: [text('a.txt')] }) })).toBe(false)
  expect(screen.queryByRole('list', { name: 'Goes along with the message' })).toBeNull()
})

test('a file that was deleted elsewhere while it is shown says so', async () => {
  window.server.on('GET /files', [fileOut({ kind: 'image', name: 'cat.png' })]).on('GET /files/{file_id}', fileOut({ kind: 'image', name: 'cat.png' }))
  const user = await window.visit('/files')
  await user.click(screen.getByRole('button', { name: 'cat.png' }))
  expect(await screen.findByRole('img', { name: 'cat.png' })).toBeTruthy()
  window.server.on('GET /files/{file_id}', () => refusal(404, 'not_found', 'This file does not exist any more.')).on('GET /files', [])
  await act(async () => {
    changed('/files')
    await settled()
  })
  expect(screen.getByText('This file does not exist any more.')).toBeTruthy()
  expect(screen.queryByRole('img', { name: 'cat.png' })).toBeNull()
})
