import { beforeEach, expect, test, vi } from 'vitest'
import type { OpenChat } from '../../core/module'
import { signOut } from '../../core/session'
import { createStore, remembered } from '../../core/store'
import { toasts } from '../../core/toasts'
import { MessageBox } from '../../chat/message-box'
import { freshChat } from '../../chat/open'
import { fileFound, fileOut, transfer } from '../../testing/files'
import { signInAs } from '../../testing/people'
import { refusal, settled, withServer } from '../../testing/server'
import { attach, attachAgain } from './attach'
import { filesIn, takeFiles, takeLongText } from './intake'

const held = withServer()
const box = () => new MessageBox({ id: 'c1', state: createStore({ chat: null, start: { project_id: null, temporary: false } }), send: () => {} } as unknown as OpenChat)
const text = (name: string) => new File(['Tea'], name, { type: 'text/plain' })

beforeEach(() => {
  signInAs()
  toasts.set([])
  localStorage.clear()
  URL.createObjectURL = () => 'blob:picture'
  URL.revokeObjectURL = vi.fn()
})

test('a file is there at once, and can be sent when Podium has it', async () => {
  held.server.on('POST /files', fileOut({ chat_id: 'c1' }))
  const made = box()
  attach([text('report.pdf')], made)
  expect(made.state.get()).toMatchObject({ blank: false, pieces: [{ name: 'report.pdf', part: null, progress: 0 }] })
  await settled()
  const [piece] = made.state.get().pieces
  expect(piece).toMatchObject({ note: '340 KB', part: { type: 'file', file_id: 'f1' }, panel: { id: 'file', value: 'f1' } })
  expect(piece!.progress).toBeUndefined()
  expect(held.server.to('POST /files')[0]!.body.chat_id).toBe('c1')
})

test('a picture is shown before it has arrived', async () => {
  vi.stubGlobal('createImageBitmap', async () => ({ width: 10, height: 10, close: () => {} }))
  held.server.on('POST /files', fileOut({ name: 'cat.png', kind: 'image' }))
  const made = box()
  attach([new File([''], 'cat.png', { type: 'image/png' })], made)
  expect(made.state.get().pieces[0]!.picture).toBe('blob:picture')
  await settled()
  expect(made.state.get().pieces[0]!.picture).toContain('/api/files/f1/content')
  expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:picture')
})

test('a file that Podium cannot read says so while there is still time to take it out', async () => {
  vi.useFakeTimers({ toFake: ['setTimeout'] })
  held.server
    .on('POST /files', fileOut({ status: 'processing' }))
    .on('GET /files/{file_id}', fileOut({ status: 'error', error: 'This PDF is locked with a password.' }))
  const made = box()
  attach([text('locked.pdf')], made)
  await settled()
  expect(made.state.get().pieces[0]!.part).not.toBeNull() // it may be sent already
  vi.advanceTimersByTime(1000)
  await settled()
  expect(made.state.get().pieces[0]!.problem).toBe('This PDF is locked with a password.')
  vi.useRealTimers()
})

test('a remark about a file is no reason not to send it', async () => {
  held.server.on('POST /files', fileOut({ error: 'This PDF has pictures of pages and no text.' }))
  const made = box()
  attach([text('scan.pdf')], made)
  await settled()
  expect(made.state.get().pieces[0]!.problem).toBeUndefined()
})

test('a refused file stays with the reason', async () => {
  held.server.on('POST /files', () => refusal(413, 'too_large', 'This file is larger than 100 MB.'))
  const made = box()
  attach([text('film.mov')], made)
  await settled()
  expect(made.state.get().pieces).toMatchObject([{ name: 'film.mov', part: null, problem: 'This file is larger than 100 MB.' }])
})

test('taking a file out stops its way, and deletes it when it had arrived already', async () => {
  held.server.on('POST /files', fileOut()).on('DELETE /files/{file_id}', null)
  const made = box()
  const [first] = attach([text('a.txt')], made)
  made.remove(first!)
  await settled()
  expect(held.server.asked).toEqual([])

  let answer = (_file: unknown) => {}
  held.server.on('POST /files', () => new Promise(resolve => (answer = resolve)))
  const [second] = attach([text('b.txt')], made)
  await settled()
  made.remove(second!) // everything is out, only the answer is missing
  answer(fileOut({ id: 'f2' }))
  await settled()
  expect(made.state.get().pieces).toEqual([])
  expect(held.server.to('DELETE /files/{file_id}').map(({ path }) => path)).toEqual(['/api/files/f2'])
})

test('no more than three files are on their way at once', async () => {
  const answers: ((file: unknown) => void)[] = []
  held.server.on('POST /files', () => new Promise(resolve => answers.push(resolve)))
  attach(['a', 'b', 'c', 'd'].map(text), box())
  await settled()
  expect(answers).toHaveLength(3)
  answers[0]!(fileOut())
  await settled()
  expect(answers).toHaveLength(4)
  answers.slice(1).forEach(answer => answer(fileOut()))
  await settled()
})

test('pasted files are taken, and text next to them wins only when it came from a document', () => {
  held.server.on('POST /files', () => new Promise(() => {}))
  const picture = new File([''], 'image.png', { type: 'image/png' })
  const made = box()
  // A cell of a spreadsheet: its text is meant, not its picture.
  expect(takeFiles(transfer({ files: [picture], texts: { 'text/plain': '12', 'text/html': '<td>12' } }), made)).toBe(false)
  expect(takeFiles(transfer({ texts: { 'text/plain': 'Hey' } }), made)).toBe(false)
  expect(made.state.get().pieces).toEqual([])
  // A picture from a page, and a file from the Finder, which also gives its name as text.
  expect(takeFiles(transfer({ files: [picture], texts: { 'text/html': '<img>' } }), made)).toBe(true)
  expect(takeFiles(transfer({ files: [text('a.txt')], texts: { 'text/plain': 'a.txt' } }), made)).toBe(true)
  expect(made.state.get().pieces.map(({ name }) => name)).toEqual(['image.png', 'a.txt'])
})

test('a folder is refused in words, and the files beside it are taken', () => {
  expect(filesIn(transfer({ files: [text('a.txt')], folders: ['Photos'] })).map(({ name }) => name)).toEqual(['a.txt'])
  expect(toasts.get()[0]!.text).toBe('A folder cannot be added. Open it and choose the files in it.')
})

test('a long text goes along as a file, and can be put into the message instead', async () => {
  held.server.on('POST /files', fileOut({ name: 'Pasted text.txt' })).on('DELETE /files/{file_id}', null)
  const made = box()
  const long = 'Tea. '.repeat(3000)
  expect(takeLongText(transfer({ texts: { 'text/plain': 'Short' } }), made)).toBe(false)
  expect(takeLongText(transfer({ texts: { 'text/plain': long } }), made)).toBe(true)
  await settled()
  expect(made.state.get().pieces).toMatchObject([{ name: 'Pasted text.txt', part: { type: 'file' } }])
  toasts.get()[0]!.action!.run()
  await settled()
  expect(made.state.get().pieces).toEqual([])
  expect(made.text()).toBe(long)
  expect(held.server.to('DELETE /files/{file_id}')).toHaveLength(1)
})

test('a file that Podium has already goes into the message without being sent again', async () => {
  held.server.on('POST /files/{file_id}/use', fileOut({ id: 'copy', chat_id: 'c1' }))
  const made = box()
  attachAgain(fileFound({ id: 'old', kind: 'image', chat_id: 'c0' }), made)
  expect(made.state.get().pieces[0]!.picture).toContain('/api/files/old/content')
  await settled()
  expect(held.server.to('POST /files/{file_id}/use').map(({ path, body }) => [path, body])).toEqual([['/api/files/old/use', { chat_id: 'c1' }]])
  expect(made.state.get().pieces).toMatchObject([{ name: 'report.pdf', part: { type: 'file', file_id: 'copy' } }])
})

test('the same file goes along only once, and stays when somebody chooses it twice', async () => {
  held.server.on('POST /files/{file_id}/use', fileOut({ id: 'library' })).on('DELETE /files/{file_id}', null)
  const made = box()
  attachAgain(fileFound({ id: 'library', chat_id: null }), made)
  await settled()
  attachAgain(fileFound({ id: 'library', chat_id: null }), made)
  await settled()
  expect(made.state.get().pieces).toHaveLength(1)
  expect(held.server.to('DELETE /files/{file_id}')).toEqual([])
})

test('a file that was taken out before Podium had copied it leaves no copy behind', async () => {
  held.server.on('POST /files/{file_id}/use', fileOut({ id: 'copy' })).on('DELETE /files/{file_id}', null)
  const made = box()
  made.remove(attachAgain(fileFound({ id: 'old' }), made))
  await settled()
  expect(made.state.get().pieces).toEqual([])
  expect(held.server.to('DELETE /files/{file_id}').map(({ path }) => path)).toEqual(['/api/files/copy?unsent=true'])
})

test('a file chosen twice stays when the second one is taken out before Podium has answered', async () => {
  held.server.on('POST /files/{file_id}/use', fileOut({ id: 'same', chat_id: 'c1' })).on('DELETE /files/{file_id}', null)
  const made = box()
  attachAgain(fileFound({ id: 'same' }), made)
  await settled()
  made.remove(attachAgain(fileFound({ id: 'same' }), made))
  await settled()
  expect(made.state.get().pieces).toMatchObject([{ part: { file_id: 'same' } }])
  expect(held.server.to('DELETE /files/{file_id}')).toEqual([])
})

test('a file that arrives after somebody signed out does not bring back what they had typed', async () => {
  let arrive = (_file: object) => {}
  held.server.on('POST /files', () => new Promise(resolve => (arrive = resolve))).on('GET /welcome', { state: 'ready' })
  const { composer } = freshChat()
  composer.write('Dear doctor')
  attach([text('letter.txt')], composer)
  await settled()
  signOut()
  arrive(fileOut())
  await settled()
  expect(remembered()).toEqual([])
  signInAs()
  expect(freshChat().composer.text()).toBe('')
})

test('a file that was deleted meanwhile says so in the message', async () => {
  held.server.on('POST /files/{file_id}/use', () => refusal(404, 'not_found', 'This file does not exist any more.'))
  const made = box()
  attachAgain(fileFound(), made)
  await settled()
  expect(made.state.get().pieces).toMatchObject([{ part: null, problem: 'This file does not exist any more.' }])
})
