// Many providers send text in clumps. This spreads a clump over the time until the next one is expected,
// so it reads like writing. Text that comes steadily is shown on the next frame, with nothing held back.

const STEADY_MS = 34 // two frames
const LONGEST_MS = 150
const HIDDEN_MS = 1000 // nobody looks, and hidden windows get no frames
const SLOW_MS = 8 // half a frame

export class Smoother {
  #waiting = ''
  #frame = 0
  #timer = 0
  #arrived: number | null = null // when the last text came
  #gap = 0 // usual time between two of them
  #due = 0 // everything has to be shown by then
  #shown = 0
  #rest = 0 // no work before this

  /** `show` gets the next piece of text. */
  constructor(private readonly show: (text: string) => void) {}

  push(text: string): void {
    const now = performance.now()
    if (this.#arrived !== null) {
      const gap = now - this.#arrived
      this.#gap = this.#gap ? this.#gap * 0.7 + gap * 0.3 : gap
    }
    this.#arrived = now
    this.#waiting += text
    const isSteady = this.#gap < STEADY_MS || matchMedia('(prefers-reduced-motion: reduce)').matches
    this.#due = now + (isSteady ? 0 : Math.min(LONGEST_MS, this.#gap))
    if (document.hidden) this.#timer ||= window.setTimeout(() => this.flush(), HIDDEN_MS)
    else if (!this.#frame) {
      this.#shown = now
      this.#frame = requestAnimationFrame(this.#next)
    }
  }

  /** Shows all of it now. For what has to come after the text. */
  flush(): void {
    cancelAnimationFrame(this.#frame)
    clearTimeout(this.#timer)
    this.#frame = this.#timer = 0
    const text = this.#waiting
    this.#waiting = ''
    if (text) this.show(text)
  }

  #next = () => {
    const now = performance.now()
    if (now < this.#rest) {
      this.#frame = requestAnimationFrame(this.#next)
      return
    }
    const passed = Math.max(SLOW_MS, now - this.#shown)
    const left = this.#due - now
    this.#shown = now
    let count = left <= passed ? this.#waiting.length : Math.ceil((this.#waiting.length * passed) / left)
    if (/[\uD800-\uDBFF]/.test(this.#waiting[count - 1] ?? '')) count++ // both halves of an emoji
    const text = this.#waiting.slice(0, count)
    this.#waiting = this.#waiting.slice(count)
    this.#frame = this.#waiting ? requestAnimationFrame(this.#next) : 0
    this.show(text)
    // React draws before this runs. After a slow update the page gets time for clicks and keys.
    queueMicrotask(() => {
      const took = performance.now() - now
      if (took > SLOW_MS) this.#rest = performance.now() + 3 * took
    })
  }
}
