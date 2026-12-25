import { ApiError, call } from '../../api/client'
import { dataOf } from '../../api/data'
import { keyOf } from '../../chat/models'
import { settings } from '../../core/settings'
import { asWav } from './record'

/** Models that did not take what this browser records, as long as the window is open. */
const wantsWav = new Set<string>()

/** What was said. Empty when nobody spoke. A recording that this browser cannot turn into WAV goes out as it is. */
export async function wordsIn(sound: Blob, signal: AbortSignal): Promise<string> {
  if (!sound.size) return ''
  const model = settings()?.transcription_model
  const send = async (body: Blob) => (await call('POST /dictation', { body, signal })).text
  if (!model) return send(sound) // the server says what is missing
  const connection = (await dataOf('GET /connections')).find(({ id }) => id === model.connection_id)
  // Programs on this computer read nothing but WAV. Over the internet it would take ten times as long.
  if (connection?.local || wantsWav.has(keyOf(model))) return send(await asWav(sound).catch(() => sound))
  try {
    return await send(sound)
  } catch (error) {
    if (!(error instanceof ApiError) || error.kind !== 'invalid_request') throw error
    const wav = await asWav(sound).catch(() => Promise.reject(error)) // what the provider said tells more
    const words = await send(wav)
    wantsWav.add(keyOf(model))
    return words
  }
}

// Straight quotes look the same at both ends, so what stands beside them tells which one it is.
const NO_SPACE_AFTER = /([\s([{<“‘«„/\-\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。，！？]|(^|[\s([{<])["'])$/u
const NO_SPACE_BEFORE = /^([\s)\]}>”’».,;:!?…/\-\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}、。，！？]|["']([\s)\]}>.,;:!?…]|$))/u

/** With a space to the words around it, where one is missing. */
export function fitted(words: string, before: string, after: string): string {
  const first = before && !NO_SPACE_AFTER.test(before) ? ' ' : ''
  const last = after && !NO_SPACE_BEFORE.test(after) ? ' ' : ''
  return first + words + last
}
