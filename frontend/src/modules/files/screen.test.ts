import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { OpenChat } from '../../core/module'
import { createStore } from '../../core/store'
import { toasts } from '../../core/toasts'
import { MessageBox } from '../../chat/message-box'
import { fileOut } from '../../testing/files'
import { signInAs } from '../../testing/people'
import { settled, withServer } from '../../testing/server'
import { canSeeScreen, takeScreenshot } from './screen'

const held = withServer()
const box = () => new MessageBox({ id: 'c1', state: createStore({ chat: null, start: { project_id: null, temporary: false } }), send: () => {} } as unknown as OpenChat)
const track = { stop: vi.fn() }
const stream = { active: true, getTracks: () => [track] }
const share = vi.fn()
const play = vi.fn()

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'Date'], now: new Date(2026, 11, 24, 22, 5, 9) })
  signInAs()
  toasts.set([])
  stream.active = true
  share.mockResolvedValue(stream)
  play.mockResolvedValue(undefined)
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { mediaDevices: { getDisplayMedia: share } }))
  vi.stubGlobal('createImageBitmap', async () => null)
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(play)
  vi.spyOn(HTMLVideoElement.prototype, 'videoWidth', 'get').mockReturnValue(800)
  vi.spyOn(HTMLVideoElement.prototype, 'videoHeight', 'get').mockReturnValue(600)
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({ drawImage: vi.fn() } as never)
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(done => done(new Blob(['shot'], { type: 'image/png' })))
  URL.createObjectURL = () => 'blob:picture'
  URL.revokeObjectURL = vi.fn()
  held.server.on('POST /files', ({ body }) => fileOut({ name: (body.file as File).name, kind: 'image' }))
})
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.clearAllMocks()
})

async function shoot(made: MessageBox): Promise<void> {
  const taken = takeScreenshot(made)
  await vi.advanceTimersByTimeAsync(10_000)
  await taken
  await settled()
}

test('a screenshot goes into the message, and nothing looks at the screen afterwards', async () => {
  const made = box()
  await shoot(made)
  expect(made.state.get().pieces).toMatchObject([{ name: 'Screenshot 2026-12-24 22.05.09.png', part: { type: 'file', file_id: 'f1' } }])
  expect(track.stop).toHaveBeenCalledOnce()
})

test('somebody who chooses nothing gets nothing, and no complaint', async () => {
  share.mockRejectedValue(new DOMException('Permission denied', 'NotAllowedError'))
  const made = box()
  await shoot(made)
  expect(made.state.get().pieces).toEqual([])
  expect(toasts.get()).toEqual([])
})

test('a system that hides the screen from the browser is named, because nobody would know', async () => {
  share.mockRejectedValue(new DOMException('Permission denied by system', 'NotAllowedError'))
  await shoot(box())
  expect(toasts.get().map(({ text }) => text)).toEqual(['Your computer does not let this browser see the screen. Allow it in the privacy settings of the computer.'])
})

test('a window that shows nothing is given up, and not watched any longer', async () => {
  play.mockReturnValue(new Promise(() => {}))
  const made = box()
  await shoot(made)
  expect(made.state.get().pieces).toEqual([])
  expect(toasts.get().map(({ text }) => text)).toEqual(['There was nothing to see there. If the window is minimised, open it first.'])
  expect(track.stop).toHaveBeenCalledOnce()
})

test('a screen that is not shared any more when the picture is taken gives none, and not a black one', async () => {
  const made = box()
  const taken = takeScreenshot(made)
  await vi.advanceTimersByTimeAsync(100)
  stream.active = false
  await vi.advanceTimersByTimeAsync(10_000)
  await taken
  expect(made.state.get().pieces).toEqual([])
  expect(toasts.get().map(({ text }) => text)).toEqual(['There was nothing to see there. If the window is minimised, open it first.'])
})

test('a picture that the browser cannot make is told too', async () => {
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(done => done(null))
  await shoot(box())
  expect(toasts.get().map(({ text }) => text)).toEqual(['There was nothing to see there. If the window is minimised, open it first.'])
})

test('phones cannot show their screen', () => {
  expect(canSeeScreen()).toBe(true)
  vi.stubGlobal('navigator', { mediaDevices: {} })
  expect(canSeeScreen()).toBe(false)
  vi.stubGlobal('navigator', {})
  expect(canSeeScreen()).toBe(false)
})
