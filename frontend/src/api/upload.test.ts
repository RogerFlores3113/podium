import { afterEach, expect, test, vi } from 'vitest'
import { fileOut } from '../testing/files'
import { refusal, withServer } from '../testing/server'
import { authorize, upload } from './client'

const held = withServer()
afterEach(() => authorize(() => null, () => {}))

function form(): FormData {
  const made = new FormData()
  made.set('file', new File(['Tea'], 'tea.txt'))
  return made
}

test('an upload tells how much of it is out, and gives back what the server answers', async () => {
  held.server.on('POST /files', fileOut())
  const seen: number[] = []
  const sent = await upload('POST /files', form(), { onProgress: part => seen.push(part) })
  expect(sent.name).toBe('report.pdf')
  expect(seen).toEqual([0.5, 1])
  expect((held.server.to('POST /files')[0]!.body.file as File).name).toBe('tea.txt')
})

test('a refused upload has the sentence of the server, and an ended session is reported', async () => {
  const signedOut = vi.fn()
  authorize(() => 'old', signedOut)
  held.server.on('POST /files', () => refusal(413, 'too_large', 'This file is larger than 100 MB.'))
  await expect(upload('POST /files', form())).rejects.toMatchObject({ kind: 'too_large', message: 'This file is larger than 100 MB.' })
  expect(signedOut).not.toHaveBeenCalled()
  held.server.on('POST /files', () => refusal(401, 'signed_out', 'Sign in again.'))
  await expect(upload('POST /files', form())).rejects.toThrow('Sign in again.')
  expect(signedOut).toHaveBeenCalledOnce()
})

test('an upload without a connection says that Podium does not answer', async () => {
  held.server.on('POST /files', () => {
    throw new TypeError('Failed to fetch')
  })
  await expect(upload('POST /files', form())).rejects.toMatchObject({ kind: 'offline', status: 0 })
})

test('an upload can be stopped, also before it began', async () => {
  held.server.on('POST /files', () => new Promise(() => {}))
  const stop = new AbortController()
  const sent = upload('POST /files', form(), { signal: stop.signal, onProgress: () => stop.abort() })
  await expect(sent).rejects.toMatchObject({ name: 'AbortError' })
  await expect(upload('POST /files', form(), { signal: stop.signal })).rejects.toMatchObject({ name: 'AbortError' })
  expect(held.server.asked).toEqual([])
})
