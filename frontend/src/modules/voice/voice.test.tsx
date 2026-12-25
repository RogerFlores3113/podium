import { act, screen } from '@testing-library/react'
import { beforeEach, describe, expect, test, vi } from 'vitest'
import { message } from '../../testing/chats'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'
import { chosenVoice, languageOf, readAloud, stopReading, voiceFor } from './reading'

const voice = (name: string, lang: string, localService = true) => ({ name, lang, localService }) as SpeechSynthesisVoice
const VOICES = [voice('Cloud English', 'en-US', false), voice('Ada', 'en-GB'), voice('Alan', 'en-US'), voice('Anna', 'de-DE')]

class Speaker extends EventTarget {
  voices = VOICES
  said: { text: string; voice: SpeechSynthesisVoice; dispatchEvent(event: Event): boolean }[] = []
  getVoices = () => this.voices
  speak = (one: Speaker['said'][number]) => this.said.push(one)
  cancel = () => (this.said = [])
}
class Utterance extends EventTarget {
  text: string
  constructor(text: string) {
    super()
    this.text = text
  }
}

let speaker: Speaker
beforeEach(() => {
  speaker = new Speaker()
  vi.stubGlobal('speechSynthesis', speaker)
  vi.stubGlobal('SpeechSynthesisUtterance', Utterance)
})

describe('in the window', () => {
  const window = withWindow()

  async function read(text: string) {
    const talk = new Talk(window.server)
    const user = await window.visit('/')
    await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{Enter}')
    await talk.ends([words(text)])
    await user.click(screen.getAllByRole('button', { name: 'More' }).at(-1)!)
    await user.click(screen.getByRole('menuitem', { name: 'Read aloud' }))
    return user
  }

  test('a reply is read without its signs, by a voice of this computer, until somebody stops it', async () => {
    const user = await read('# Beans\n\nSow **late**.\n\n```\nlet x\n```')
    expect(speaker.said.map(one => [one.text, one.voice.name])).toEqual([
      ['Beans', 'Alan'],
      ['Sow late.', 'Alan'],
    ])
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    expect([speaker.said, screen.queryByText('Reading aloud')]).toEqual([[], null])
  })

  test('the message in the corner goes when the last word is said', async () => {
    await read('Sow late.')
    expect(screen.getByText('Reading aloud')).toBeTruthy()
    act(() => void speaker.said[0]!.dispatchEvent(new Event('end')))
    expect(screen.queryByText('Reading aloud')).toBeNull()
  })

  test('without a voice for the language it says so', async () => {
    await read('Сажайте фасоль в мае, когда тепло.')
    expect(screen.getByText('This computer has no voice for Russian.')).toBeTruthy()
    expect(speaker.said).toEqual([])
  })

  test('the voice can be chosen, and only among those that keep the text here', async () => {
    const user = await window.visit('/settings/general')
    const select = await screen.findByRole<HTMLSelectElement>('combobox', { name: 'Voice for reading aloud' })
    expect([...select.options].map(option => option.text)).toEqual(['The usual one', 'Ada', 'Alan', 'Anna'])
    await user.selectOptions(select, 'Ada')
    expect(voiceFor('en', VOICES.slice(1))!.name).toBe('Ada')
  })
})

test('while the voices are still being found, only the reply that was asked for last is read', async () => {
  speaker.voices = []
  const first = readAloud(message('a', null, { parts: [words('First.')] }))
  const second = readAloud(message('b', null, { parts: [words('Second.')] }))
  speaker.voices = VOICES
  speaker.dispatchEvent(new Event('voiceschanged'))
  await Promise.all([first, second])
  expect(speaker.said.map(one => one.text)).toEqual(['Second.'])
  stopReading()
})

test('a voice fits when it speaks the language, best with the same country', () => {
  const own = VOICES.slice(1)
  expect(voiceFor('en-US', own)!.name).toBe('Alan')
  expect(voiceFor('de', own)!.name).toBe('Anna')
  expect(voiceFor('fr', own)).toBeUndefined()
  chosenVoice.set('Ada')
  expect([voiceFor('en-US', own)!.name, voiceFor('de', own)!.name]).toEqual(['Ada', 'Anna'])
  chosenVoice.set('')
})

test('the language is one of the person’s own when it is written with these letters', () => {
  expect(languageOf('Guten Morgen', ['de-DE', 'en'])).toBe('de-DE')
  expect(languageOf('豆は五月に蒔きます', ['de-DE'])).toBe('ja')
  expect(languageOf('Сажайте фасоль', ['de', 'uk'])).toBe('uk')
  expect(languageOf('The word мир means peace and world', ['en-GB'])).toBe('en-GB')
  expect(languageOf('', ['ja'])).toBe('en')
})
