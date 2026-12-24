import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { beforeEach, expect, test, vi } from 'vitest'
import { chatOf, openChat } from '../../chat/open'
import { command, run } from '../../core/commands'
import { me } from '../../core/me'
import { navigate } from '../../core/router'
import { chat, message, MODEL } from '../../testing/chats'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { Talk, words as said } from '../../testing/talk'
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
const isOff = () => waitFor(() => expect(microphone.stop).toHaveBeenCalledOnce())

/** The browser asks for the microphone, until the test allows it. */
function untilAllowed(): () => void {
  let allow = (_stream: object) => {}
  allowed.mockReturnValue(new Promise(done => (allow = done)))
  return () => allow({ getTracks: () => [microphone] })
}

/** The words are on their way, until the test lets them arrive. */
function untilWritten(): (text: string) => Promise<void> {
  let arrive = (_answer: object) => {}
  window.server.on('POST /dictation', () => new Promise(done => (arrive = done)))
  return text => act(async () => {
    await settled()
    arrive({ text })
    await settled()
  })
}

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

test.each([
  ['is switched off', [connection({ enabled: false }), connection({ id: 'other' })]],
  ['was removed in another window', [connection({ id: 'other' })]],
])('there is no microphone when the provider of its model %s', async (_, connections) => {
  window.server.on('GET /connections', connections)
  await window.visit('/', speaker)
  expect(screen.queryByRole('button', { name: 'Dictate' })).toBeNull()
  expect(command('dictate')!.when!()).toBe(false)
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

test.each<[string, (user: UserEvent) => unknown]>([
  ['cancels', user => user.click(button('Cancel'))],
  ['presses Esc', user => user.keyboard('{Escape}')],
  ['leaves the chat', () => act(() => navigate('/settings/models'))],
  ['signs out', () => act(() => me.set(null))],
])('who %s while the browser still asks is not listened to', async (_, goAway) => {
  const allow = untilAllowed()
  const user = await window.visit('/', speaker)
  await user.click(screen.getByRole('button', { name: 'Dictate' }))
  await screen.findByRole('button', { name: 'Cancel' })
  await goAway(user)
  await waitFor(() => expect(line()).toBeNull())
  allow()
  await isOff()
  expect(line()).toBeNull()
  expect(sent()).toEqual([])
})

test('who has left before Podium is ready is not even asked for the microphone', async () => {
  await window.visit('/', speaker)
  act(() => {
    fireEvent.click(screen.getByRole('button', { name: 'Dictate' }))
    navigate('/settings/models')
  })
  await act(() => import('./dictation').then(settled))
  expect(allowed).not.toHaveBeenCalled()
})

test('a microphone that is on goes off when the recording cannot begin', async () => {
  vi.stubGlobal('MediaRecorder', class extends Recorder {
    override start() {
      throw new DOMException('', 'NotSupportedError')
    }
  })
  const user = await window.visit('/', speaker)
  await user.click(screen.getByRole('button', { name: 'Dictate' }))
  await screen.findByText(/Something went wrong/)
  expect(microphone.stop).toHaveBeenCalledOnce()
  expect(line()).toBeNull()
})

test('signing out switches the microphone off, and nothing is sent', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  act(() => me.set(null))
  await isOff()
  await act(settled)
  expect(sent()).toEqual([])
})

test('the microphone goes off when the chat is deleted in another window', async () => {
  window.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'r1' }), messages: [message('q1', null), message('r1', 'q1')], run_id: null })
  const user = await window.visit('/c/c1', speaker)
  await dictate(user)
  window.server.on('GET /chats/{chat_id}', refusal(404, 'not_found', 'This chat does not exist.'))
  act(() => openChat('c1')!.refresh())
  await screen.findByText('This chat does not exist any more.')
  await isOff()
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

test('a recording that failed is still there after a look at many other chats', async () => {
  window.server.on('POST /dictation', refusal(422, 'network', 'Ears does not answer.'))
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await screen.findByText('Ears does not answer.')
  act(() => navigate('/settings/models'))
  await waitFor(() => expect(line()).toBeNull())
  for (let number = 0; number < 12; number++) chatOf(`other-${number}`)
  act(() => navigate('/'))
  await waitFor(() => expect(line()).toBeTruthy())
})

test('Enter that is held down on Done does not send the message without the words', async () => {
  const arrive = untilWritten()
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Buy ')
  await dictate(user)
  await user.keyboard('{Enter>5/}')
  await arrive('beans.')
  expect(box().value).toBe('Buy beans.')
  expect(window.server.to('POST /runs')).toEqual([])
})

test('the button of the microphone tries again as well', async () => {
  window.server.on('POST /dictation', refusal(422, 'network', 'Ears does not answer.'))
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await screen.findByText('Ears does not answer.')
  window.server.on('POST /dictation', { text: 'Beans.' })
  await user.click(screen.getByRole('button', { name: 'Dictate' }))
  await waitFor(() => expect(box().value).toBe('Beans.'))
})

test('who types on while the words are written down gets them before that, and not in the middle of a word', async () => {
  const arrive = untilWritten()
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Buy ')
  await dictate(user)
  await user.click(button('Done'))
  await user.keyboard('mil')
  await arrive('beans.')
  await user.keyboard('k')
  expect(box().value).toBe('Buy beans. milk')
})

test('words that come after the message was sent begin the next one', async () => {
  const talk = new Talk(window.server)
  const arrive = untilWritten()
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Buy ')
  await dictate(user)
  await user.click(button('Done'))
  await user.keyboard('milk{Enter}Als')
  await talk.ends([said('Done.')])
  await arrive('Water the beans.')
  await user.keyboard('o')
  expect(box().value).toBe('Water the beans. Also')
})

test('what was selected is replaced', async () => {
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Buy milk now', { initialSelectionStart: 0 })
  box().setSelectionRange(4, 8)
  await dictate(user)
  await user.click(button('Done'))
  await waitFor(() => expect(box().value).toBe('Buy beans for tomorrow. now'))
  expect(box().selectionStart).toBe('Buy beans for tomorrow.'.length)
})

test('words that arrive do not take the focus from another field', async () => {
  const arrive = untilWritten()
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  const other = document.body.appendChild(document.createElement('input'))
  const left = vi.fn()
  other.addEventListener('blur', left)
  other.focus()
  await arrive('Beans.')
  expect(box().value).toBe('Beans.')
  expect(left).not.toHaveBeenCalled()
  other.remove()
})

test('on a touch screen the keyboard stays closed', async () => {
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { media, matches: media === '(pointer: coarse)' }))
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await waitFor(() => expect(box().value).toBe('beans for tomorrow.'))
  expect(document.activeElement).not.toBe(box())
})

test('that the words are there is said to who cannot see them', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await waitFor(() => expect(screen.getAllByRole('status').map(({ textContent }) => textContent)).toContain('Written down'))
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

test('a microphone that is pulled out ends the recording, which is said, and what was heard is kept', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  act(() => Recorder.last.stop())
  await screen.findByText('The microphone was switched off, so the recording has ended.')
  await waitFor(() => expect(box().value).toBe('beans for tomorrow.'))
})

test('Esc ends the recording wherever the focus is, and a reply that is being written goes on', async () => {
  const talk = new Talk(window.server)
  window.server.on('POST /runs/{run_id}/stop', null)
  const user = await window.visit('/', speaker)
  await user.type(box(), 'Hello{Enter}')
  await talk.says(said('Good'))
  await dictate(user)
  await user.type(box(), 'Note: {Escape}')
  await waitFor(() => expect(box().value).toBe('Note: beans for tomorrow.'))
  expect(window.server.to('POST /runs/{run_id}/stop')).toEqual([])
})

test('the browser asks before a window is closed that is still listening', async () => {
  const closes = () => !globalThis.dispatchEvent(new Event('beforeunload', { cancelable: true }))
  const user = await window.visit('/', speaker)
  expect(closes()).toBe(false)
  await dictate(user)
  expect(closes()).toBe(true)
  await user.click(button('Cancel'))
  expect(closes()).toBe(false)
})

test('a browser that forgets what kind of recording it made is reminded by its pieces', async () => {
  const user = await window.visit('/', speaker)
  await dictate(user)
  Recorder.last.mimeType = '' // gone as soon as it ends
  act(() => Recorder.last.stop(new Blob(['spoken'], { type: 'audio/ogg; codecs=opus' })))
  await waitFor(() => expect(sent()).toEqual(['audio/ogg; codecs=opus']))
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

test('a recording that this browser cannot turn into a WAV file goes out as it is', async () => {
  vi.stubGlobal('OfflineAudioContext', class {
    decodeAudioData = () => Promise.reject(new DOMException('', 'EncodingError'))
  })
  window.server.on('GET /connections', [connection({ local: true })]).on('POST /dictation', refusal(422, 'invalid_request', 'Too short.'))
  const user = await window.visit('/', speaker)
  await dictate(user)
  await user.click(button('Done'))
  await screen.findByText('Too short.')
  expect(sent()).toEqual(['audio/webm;codecs=opus'])
})

test('what the provider said is shown when the browser cannot read the recording either', async () => {
  vi.stubGlobal('OfflineAudioContext', class {
    decodeAudioData = () => Promise.reject(new DOMException('', 'EncodingError'))
  })
  window.server.on('POST /dictation', refusal(422, 'invalid_request', 'Too short.'))
  const user = await window.visit('/', someone({ transcription_model: { ...MODEL, model_id: 'short-1' } }))
  await dictate(user)
  await user.click(button('Done'))
  await screen.findByText('Too short.')
})

test('after ten minutes a recording ends by itself, and says why', async () => {
  const user = await window.visit('/', speaker)
  vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ['setTimeout', 'clearTimeout'] })
  try {
    await dictate(user)
    await act(() => vi.advanceTimersByTimeAsync(599_000))
    expect(sent()).toEqual([])
    await act(() => vi.advanceTimersByTimeAsync(1_000))
    expect(sent()).toHaveLength(1)
    expect(screen.getByText('A recording ends after ten minutes. Dictate again to go on.')).toBeTruthy()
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
  ['Beans', 'He said "yes"', '"No"', ' Beans '],
  ['beans', 'He said "', '".', 'beans'],
])('%j between %j and %j gets the spaces that are missing', (words, before, after, whole) => {
  expect(fitted(words, before, after)).toBe(whole)
})
