import { afterEach, expect, test, vi } from 'vitest'
import type { FilePart } from '../api/types'
import { panel } from '../core/layout'
import { modules, register } from '../core/registry'
import { signInAs, someone } from '../testing/people'
import { refusal, settled, withServer } from '../testing/server'
import { dropFiles, fileAddress, openFile } from './files'

const held = withServer()
const FILE: FilePart = { type: 'file', file_id: 'f1', name: 'a.pdf', mime: 'application/pdf', kind: 'pdf', size: 2000 }
afterEach(() => {
  modules.set([])
  panel.set(null)
})

test('the address of a file has the key of the person, because a picture cannot send a header', () => {
  signInAs({ ...someone(), files_key: 'k1' })
  expect(fileAddress('f1')).toBe('/api/files/f1/content?key=k1')
})

test('a file opens beside the page, or in its own window while nothing can show it here', () => {
  signInAs(someone())
  const open = vi.fn()
  vi.stubGlobal('open', open)
  openFile('f1')
  expect(open).toHaveBeenCalledWith(fileAddress('f1'), '_blank', 'noopener')
  expect(panel.get()).toBeNull()
  register({ id: 'files', name: 'Files', about: '', fills: { panel: [{ id: 'file', view: () => null }] } })
  openFile('f1')
  expect(panel.get()).toEqual({ id: 'file', value: 'f1' })
})

test('files that were taken out before sending are deleted, and nothing else is', async () => {
  held.server.on('DELETE /files/{file_id}', null)
  dropFiles([null, { type: 'text', text: 'Hi', step: 0 }, FILE])
  await settled()
  expect(held.server.asked.map(({ path }) => path)).toEqual(['/api/files/f1?unsent=true'])
})

test('a file that cannot be deleted is no reason to disturb anybody', async () => {
  held.server.on('DELETE /files/{file_id}', () => refusal(500, 'broken', 'It broke.'))
  dropFiles([FILE])
  await expect(settled()).resolves.toBeUndefined()
})
