import { act, screen, waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { beforeEach, expect, test, vi } from 'vitest'
import { run } from '../../core/commands'
import { navigate } from '../../core/router'
import { MODEL } from '../../testing/chats'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { connection, withWindow } from '../../testing/window'
import { asWav } from './record'
import { fitted } from './words'

const window = withWindow()
const speaker = someone({ transcription_model: { ...MODEL, model_id: 'listen-1' } })

/** Stands in for the recorder of the browser. Ending it by itself is what happens when the microphone is pulled out. */
class Recorder extends EventTarget {
  static last: Recorder
  state = 'inactive'
  mimeType = 'audio/webm;codecs=opus'
  constructor() {
    super()
    Recorder.last = this
  }
  start() {
    this.state = 'recording'
  }
  stop(data = new Blob(['spoken'])) {
    this.state = 'inactive'
    this.dispatchEvent(Object.assign(new Event('dataavailable'), { data }))
    this.dispatchEvent(new Event('stop'))
  }
}
const microphone = { stop: vi.fn() }
const allowed = vi.fn<() => Promise<object>>()

beforeEach(() => {
  microphone.stop.mockReset()
  allowed.mockReset().mockImplementation(async () => ({ getTracks: () => [microphone] }))
  vi.stubGlobal('MediaRecorder', Recorder)
  vi.stubGlobal('AudioContext', class {
    createAnalyser = () => ({ fftSize: 4, getFloatTimeDomainData: (samples: Float32Array) => samples.fill(0.1) })
    createMediaStreamSource = () => ({ connect() {} })
    close = async () => {}
  })
  vi.stubGlobal('OfflineAudioContext', class {
    decodeAudioData = async () => ({ getChannelData: () => Float32Array.of(0, 0.5, -1, 2) })
  })
  Object.defineProperty(navigator, 'mediaDevices', { value: { getUserMedia: allowed }, configurable: true })
  window.server.on('POST /dictation', { text: 'beans for tomorrow.' })
  return () => {
    vi.unstubAllGlobals()
    Reflect.deleteProperty(navigator, 'mediaDevices')
  }
})

const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
const line = () => screen.queryByRole('group', { name: 'Dictation' })
const button = (name: string) => within(line()!).getByRole('button', { name })
const sent = () => window.server.to('POST /dictation').map(({ body }) => (body as Blob).type)

/** Until Podium listens. */
async function dictate(user: UserEvent) {
  await user.click(screen.getByRole('button', { name: 'Dictate' }))
  await screen.findByRole('button', { name: 'Done' })
}

test('what was said lands where the cursor is, and the microphone is let go', async () => {
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Buy and water them{ArrowLeft>15/}')
  await dictate(user)
  expect(document.activeElement).toBe(button('Done'))
  await user.keyboard('{Enter}')
  await waitFor(() => expect(box().value).toBe('Buy beans for tomorrow. and water them'))
  expect(document.activeElement).toBe(box())
  expect(line()).toBeNull()
  expect(sent()).toEqual(['audio/webm;codecs=opus'])
  expect(microphone.stop).toHaveBeenCalledOnce()
})

test('there is no microphone without a model that listens', async () => {
  await window.visit('/')
  expect(screen.queryByRole('button', { name: 'Dictate' })).toBeNull()
})

test('the button and its command end what they began', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  expect(screen.getByRole('button', { name: 'Dictate' }).getAttribute('aria-pressed')).toBe('true')
  act(() => run('dictate'))
  await waitFor(() => expect(box().value).toBe('beans for tomorrow.'))
})

test('Esc ends the recording and keeps what was said', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.keyboard('{Escape}')
  await waitFor(() => expect(box().value).toBe('beans for tomorrow.'))
})

test('a cancelled recording goes nowhere', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Cancel'))
  await act(settled)
  expect(line()).toBeNull()
  expect(sent()).toEqual([])
  expect(microphone.stop).toHaveBeenCalledOnce()
  expect(document.activeElement).toBe(box())
})

test('who cancels while the browser still asks is not listened to', async () => {
  let allow = (_stream: object) => {}
  allowed.mockReturnValue(new Promise(done => (allow = done)))
  const user = await window.visit('/', speaker)
  await user.click(screen.getByRole('button', { name: 'Dictate' }))
  await user.click(await screen.findByRole('button', { name: 'Cancel' }))
  allow({ getTracks: () => [microphone] })
  await act(settled)
  expect(microphone.stop).toHaveBeenCalledOnce()
  expect(line()).toBeNull()
  expect(sent()).toEqual([])
})

test.each([
  ['NotAllowedError', 'Podium may not use the microphone. Allow it in your browser, then try again.'],
  ['NotFoundError', 'No microphone was found.'],
  ['NotReadableError', 'The microphone does not answer. Another program may be using it.'],
])('after a %s it says what to do', async (name, words) => {
  allowed.mockRejectedValue(new DOMException('', name))
  const user = await window.visit('/', speaker)
  await user.click(screen.getByRole('button', { name: 'Dictate' }))
  await screen.findByText(words)
  expect(line()).toBeNull()
})

test('a recording that could not be written down is kept, and nobody has to say it again', async () => {
  window.server.on('POST /dictation', refusal(422, 'network', 'Ears does not answer.'))
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await screen.findByText('Ears does not answer.')
  window.server.on('POST /dictation', { text: 'Beans.' })
  await user.click(button('Try again'))
  await waitFor(() => expect(box().value).toBe('Beans.'))
  expect(sent()).toHaveLength(2)
})

test('a recording that could not be written down can be thrown away', async () => {
  window.server.on('POST /dictation', refusal(422, 'network', 'Ears does not answer.'))
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await user.click(await screen.findByRole('button', { name: 'Discard' }))
  expect(line()).toBeNull()
  expect(box().value).toBe('')
})

test('where nobody spoke it says so, and the text stays as it is', async () => {
  window.server.on('POST /dictation', { text: '' })
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Buy')
  await dictate(user)
  await user.click(button('Done'))
  await screen.findByText('Nothing was heard.')
  expect(box().value).toBe('Buy')
})

test('a recording without any sound is not sent', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  act(() => Recorder.last.stop(new Blob([])))
  await screen.findByText('Nothing was heard.')
  expect(sent()).toEqual([])
})

test('leaving the chat ends the recording, and its words wait there', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  act(() => navigate('/settings/models'))
  await waitFor(() => expect(sent()).toHaveLength(1))
  await act(settled)
  act(() => navigate('/'))
  await waitFor(() => expect(box().value).toBe('beans for tomorrow.'))
})

test('programs on this computer get a WAV file, which is all they can read', async () => {
  window.server.on('GET /connections', [connection({ local: true })])
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await waitFor(() => expect(box().value).toBe('beans for tomorrow.'))
  expect(sent()).toEqual(['audio/wav'])
})

test('a provider that refuses the recording gets it as a WAV file, and the next one at once', async () => {
  window.server.on('POST /dictation', ({ body }) => (body.type === 'audio/wav' ? { text: 'Beans.' } : refusal(422, 'invalid_request', 'Not a format it knows.')))
  const user = await window.visit('/', someone({ transcription_model: { ...MODEL, model_id: 'picky-1' } }))
  for (const value of ['Beans.', 'Beans. Beans.']) {
    await dictate(user)
    await user.click(button('Done'))
    await waitFor(() => expect(box().value).toBe(value))
  }
  expect(sent()).toEqual(['audio/webm;codecs=opus', 'audio/wav', 'audio/wav'])
})

test('after ten minutes a recording ends by itself', async () => {
  const user = await window.visit('/', speaker)
  vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] })
  try {
    await dictate(user)
    await act(() => vi.advanceTimersByTimeAsync(599_000))
    expect(sent()).toEqual([])
    await act(() => vi.advanceTimersByTimeAsync(1_000))
    expect(sent()).toHaveLength(1)
  } finally {
    vi.useRealTimers()
  }
})

test('a WAV file says how it is to be read, and too loud a sound is cut off', async () => {
  const bytes = await (await asWav(new Blob(['spoken']))).arrayBuffer()
  const view = new DataView(bytes)
  const word = (at: number) => new TextDecoder().decode(bytes.slice(at, at + 4))
  expect([word(0), word(8), word(12), word(36)]).toEqual(['RIFF', 'WAVE', 'fmt ', 'data'])
  expect([view.getUint32(4, true), view.getUint32(24, true), view.getUint32(40, true)]).toEqual([44, 16_000, 8])
  expect([...new Int16Array(bytes, 44)]).toEqual([0, 16_383, -32_767, 32_767])
})

test.each([
  ['Beans', '', '', 'Beans'],
  ['beans', 'Buy', 'now', ' beans '],
  ['beans', 'Buy ', ', please', 'beans'],
  ['beans', '(', ')', 'beans'],
  ['beans', 'line\n', '\nline', 'beans'],
  ['豆を買う。', '明日', '水をやる', '豆を買う。'],
])('%j between %j and %j gets the spaces that are missing', (words, before, after, whole) => {
  expect(fitted(words, before, after)).toBe(whole)
})
