import { sentence } from '../../api/client'
import { current, hold } from '../../chat/open'
import { isTouch } from '../../core/layout'
import type { Composer } from '../../core/module'
import { createStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { Line } from './line'
import { record, type Recording } from './record'
import { running, written } from './running'
import { fitted, wordsIn } from './words'

const LONGEST_MS = 10 * 60_000

export type Phase =
  | { name: 'starting' }
  | { name: 'writing'; again: boolean }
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
  /** Comes along with it: nobody is listened to before there is something to see. */
  readonly Line = Line
  readonly phase = createStore<Phase>({ name: 'starting' })
  #recording: Recording | null = null
  #sound: Blob | null = null
  #given = new AbortController()
  #isAsked = false
  #isShown = false
  #isEnough = false
  /** Else the chat, and the recording with it, would be gone after a look at a dozen others. */
  readonly #letGo: () => void

  constructor(readonly composer: Composer) {
    this.#letGo = hold(composer.chat)
  }

  /** Its line is on the page until the returned function is called. The microphone is on for no longer than that. */
  shown(): () => void {
    this.#isShown = true
    if (!this.#isAsked) void this.#listen()
    return () => {
      this.#isShown = false
      setTimeout(() => this.#isShown || this.finish()) // unless it was only drawn anew
    }
  }

  /** Listens until somebody ends it, leaves the chat, or has spoken for very long. */
  async #listen(): Promise<void> {
    this.#isAsked = true
    try {
      this.#recording = await record()
    } catch (error) {
      if (this.#isGone) return
      this.#leave()
      toast(WHY[(error as Error).name] ?? sentence(error), { bad: true })
      return
    }
    if (this.#isGone) return this.#recording.stop() // cancelled while the browser asked for the microphone
    this.phase.set({ name: 'listening', since: Date.now(), level: this.#recording.level })
    const timer = setTimeout(() => {
      this.finish()
      toast('A recording ends after ten minutes. Dictate again to go on.')
    }, LONGEST_MS)
    this.#sound = await this.#recording.whole
    clearTimeout(timer)
    if (!this.#isEnough) toast('The microphone was switched off, so the recording has ended.')
    await this.write()
  }

  /** The button again: enough was said, or once more what did not work. */
  goOn(): void {
    if (this.phase.get().name === 'failed') void this.write()
    else this.finish()
  }

  /** Enough was said. */
  finish(): void {
    this.#isEnough = true
    if (this.#recording) this.#recording.stop()
    else if (!this.#isGone) this.cancel()
  }

  /** Nobody wants the words. */
  cancel(): void {
    this.#isEnough = true
    this.#leave()
    this.#recording?.stop()
    this.#given.abort()
    this.#focus()
  }

  /** Puts the words where the cursor was. When that fails the recording stays, so that nobody has to say it again. */
  async write(): Promise<void> {
    if (this.#isGone) return
    this.phase.set({ name: 'writing', again: this.phase.get().name === 'failed' })
    this.#focus()
    const [before, after] = this.composer.around()
    const text = this.composer.text()
    try {
      const words = await wordsIn(this.#sound!, this.#given.signal)
      if (this.#isGone) return
      this.#leave()
      if (!words) return void toast('Nothing was heard.')
      // Who has typed on since then wants the words before that, and not in the middle of it.
      const now = this.composer.text()
      const start = now.startsWith(before) ? before.length : 0
      const end = now === text ? text.length - after.length : start
      this.composer.write(fitted(words, now.slice(0, start), now.slice(end)), [start, end])
      written.set(this.composer)
    } catch (error) {
      if (!this.#isGone) this.phase.set({ name: 'failed', why: sentence(error) })
    }
  }

  get #isGone(): boolean {
    return running.get().get(this.composer) !== this
  }

  #leave(): void {
    this.#letGo()
    if (!this.#isGone) running.set(now => new Map([...now].filter(([composer]) => composer !== this.composer)))
  }

  /** The buttons go away, and with them the focus. Who is busy somewhere else by now stays there. */
  #focus(): void {
    const { activeElement } = document
    if (!isTouch() && (activeElement === document.body || activeElement?.closest('.composer'))) this.composer.focus()
  }
}

export function begin(composer: Composer): void {
  if (running.get().has(composer) || current.get()?.composer !== composer) return
  written.set(null)
  running.set(now => new Map(now).set(composer, new Dictation(composer)))
}
