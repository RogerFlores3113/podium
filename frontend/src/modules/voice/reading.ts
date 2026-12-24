// Reads replies aloud with the voices of this computer. Voices of a company would send it the text, so they are left out.
import type { Message } from '../../api/types'
import { createKept } from '../../core/store'
import { dismiss, toast } from '../../core/toasts'
import { plainBlocks } from '../../markdown/plain'

/** The name of the voice that somebody chose in this browser. */
export const chosenVoice = createKept('voice', '')

const VOICES_MS = 1500
let isReading = 0 // the message in the corner that belongs to it
let asked = 0 // how often something was to be read or stopped

export async function readAloud({ parts }: Message): Promise<void> {
  stopReading()
  const texts = parts.flatMap(part => (part.type === 'text' ? plainBlocks(part.text) : []))
  if (!texts.length) return void toast('There is nothing to read aloud in this reply.')
  const language = languageOf(texts.join(' '))
  const now = asked
  const voices = await localVoices()
  if (now !== asked) return // meanwhile another reply was to be read
  const voice = voiceFor(language, voices)
  if (!voice) return void toast(`This computer has no voice for ${nameOf(language)}.`, { bad: true })
  const said = texts.map(text => Object.assign(new SpeechSynthesisUtterance(text), { voice, lang: voice.lang }))
  const mine = (isReading = toast('Reading aloud', { stays: true, action: { name: 'Stop', run: stopReading }, onEnd: stopReading }))
  const over = () => isReading === mine && stopReading()
  said.at(-1)!.addEventListener('end', over)
  for (const one of said) {
    one.addEventListener('error', over)
    speechSynthesis.speak(one)
  }
}

export function stopReading(): void {
  asked++
  const before = isReading
  if (!before) return
  isReading = 0 // first, because closing the message comes back here
  dismiss(before)
  speechSynthesis.cancel()
}

export const canStop = (): boolean => isReading !== 0

/** Browsers find the voices a moment after they were asked for the first time. */
export async function localVoices(): Promise<SpeechSynthesisVoice[]> {
  const now = () => speechSynthesis.getVoices().filter(voice => voice.localService)
  if (speechSynthesis.getVoices().length) return now()
  await new Promise(resolve => {
    speechSynthesis.addEventListener('voiceschanged', resolve, { once: true })
    setTimeout(resolve, VOICES_MS)
  })
  return now()
}

/** The chosen voice when it speaks this language, otherwise the first that does. */
export function voiceFor(language: string, voices: SpeechSynthesisVoice[]): SpeechSynthesisVoice | undefined {
  const main = (tag: string) => tag.split(/[-_]/)[0]!.toLowerCase()
  const fitting = voices.filter(voice => main(voice.lang) === main(language))
  return fitting.find(voice => voice.name === chosenVoice.get()) ?? fitting.find(voice => voice.lang.replace('_', '-') === language) ?? fitting[0]
}

const SCRIPTS: readonly [letters: RegExp, script: string, usual: string][] = [
  [/[\p{Script=Hiragana}\p{Script=Katakana}]/u, 'Jpan', 'ja'],
  [/\p{Script=Hangul}/u, 'Kore', 'ko'],
  [/\p{Script=Han}/u, 'Hans', 'zh'],
  [/\p{Script=Cyrillic}/u, 'Cyrl', 'ru'],
  [/\p{Script=Greek}/u, 'Grek', 'el'],
  [/\p{Script=Arabic}/u, 'Arab', 'ar'],
  [/\p{Script=Hebrew}/u, 'Hebr', 'he'],
  [/\p{Script=Devanagari}/u, 'Deva', 'hi'],
  [/\p{Script=Thai}/u, 'Thai', 'th'],
]

/** One of the person's own languages that is written with these letters, otherwise the usual one for them. */
export function languageOf(text: string, own: readonly string[] = navigator.languages): string {
  const count = (letters: RegExp) => text.match(new RegExp(letters, 'gu'))?.length ?? 0
  const most = text.replace(/[^\p{L}]/gu, '').length / 5 // a single foreign name does not change the language
  const [, script, usual] = SCRIPTS.find(([letters]) => count(letters) > most) ?? [null, 'Latn', 'en']
  return own.find(tag => new Intl.Locale(tag).maximize().script === script) ?? usual
}

const nameOf = (language: string) => new Intl.DisplayNames(undefined, { type: 'language' }).of(language) ?? language
