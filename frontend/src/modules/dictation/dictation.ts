import { sentence } from '../../api/client'
import { current } from '../../chat/open'
import { isTouch } from '../../core/layout'
import type { Composer } from '../../core/module'
import { createStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { record, type Recording } from './record'
import { running } from './running'
import { fitted, wordsIn } from './words'

const LONGEST_MS = 10 * 60_000

export type Phase =
  | { name: 'starting' | 'writing' }
  | { name: 'listening'; since: number; level(): number }
  | { name: 'failed'; why: string }

/** Why there is no recording, by the names that browsers give their errors. */
const WHY: Record<string, string> = {
  NotAllowedError: 'Podium may not use the microphone. Allow it in your browser, then try again.',
  NotFoundError: 'No microphone was found.',
  NotReadableError: 'The microphone does not answer. Another program may be using it.',
}

/** One recording on its way into one message box. */
export class Dictation {
  readonly phase = createStore<Phase>({ name: 'starting' })
  #recording: Recording | null = null
  #sound: Blob | null = null
  #given = new AbortController()

  constructor(readonly composer: Composer) {}

  /** Listens until somebody ends it, leaves the chat, or has spoken for very long. */
  async listen(): Promise<void> {
    try {
      this.#recording = await record()
    } catch (error) {
      this.#leave()
      toast(WHY[(error as Error).name] ?? sentence(error), { bad: true })
      return
    }
    if (this.#isGone) return this.#recording.stop() // cancelled while the browser asked for the microphone
    this.phase.set({ name: 'listening', since: Date.now(), level: this.#recording.level })
    const timer = setTimeout(() => this.finish(), LONGEST_MS)
    const forget = current.subscribe(() => setTimeout(() => this.#isOnPage || this.finish()))
    this.#sound = await this.#recording.whole
    clearTimeout(timer)
    forget()
    await this.write()
  }

  /** Enough was said. */
  finish(): void {
    if (this.#recording) this.#recording.stop()
    else this.cancel()
  }

  /** Nobody wants the words. */
  cancel(): void {
    this.#leave()
    this.#recording?.stop()
    this.#given.abort()
    if (!isTouch()) this.composer.focus() // the button goes away
  }

  /** Puts the words where the cursor is. When that fails the recording stays, so that nobody has to say it again. */
  async write(): Promise<void> {
    if (this.#isGone) return
    this.phase.set({ name: 'writing' })
    if (!isTouch()) this.composer.focus() // the button goes away
    try {
      const words = await wordsIn(this.#sound!, this.#given.signal)
      if (this.#isGone) return
      this.#leave()
      if (!words) return void toast('Nothing was heard.')
      const before = document.activeElement
      this.composer.write(fitted(words, ...this.composer.around()))
      if (before instanceof HTMLElement && before !== document.body) before.focus() // they may be busy somewhere else
    } catch (error) {
      if (!this.#isGone) this.phase.set({ name: 'failed', why: sentence(error) })
    }
  }

  get #isGone(): boolean {
    return running.get().get(this.composer) !== this
  }

  get #isOnPage(): boolean {
    return current.get()?.composer === this.composer
  }

  #leave(): void {
    if (!this.#isGone) running.set(now => new Map([...now].filter(([composer]) => composer !== this.composer)))
  }
}

export async function begin(composer: Composer): Promise<void> {
  if (running.get().has(composer)) return
  const dictation = new Dictation(composer)
  running.set(now => new Map(now).set(composer, dictation))
  await dictation.listen()
}
