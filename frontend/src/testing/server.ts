import { afterEach, beforeEach, vi } from 'vitest'
import type { Frame } from '../chat/frames'
import type { Route } from '../api/client'

export interface Asked {
  route: string
  path: string
  body: Record<string, any>
}
type Reply = unknown | Response | ((asked: Asked) => unknown)

/** A server that answers what a test tells it to, and remembers what it was asked. */
export class FakeServer {
  readonly asked: Asked[] = []
  #replies: [method: string, pattern: RegExp, route: string, reply: Reply][] = []

  /** `null` answers without content. Functions can throw to be out of reach. */
  on(route: Route, reply: Reply): this {
    const [method, path] = route.split(' ') as [string, string]
    this.#replies.unshift([method, new RegExp(`^/api${path.replace(/\{\w+\}/g, '[^/?]+')}(\\?|$)`), route, reply])
    return this
  }

  to(route: Route): Asked[] {
    return this.asked.filter(asked => asked.route === route)
  }

  answer = async (url: string, request: RequestInit = {}): Promise<Response> => {
    const method = request.method ?? 'GET'
    const known = this.#replies.find(([verb, pattern]) => verb === method && pattern.test(url))
    if (!known) throw new Error(`The test did not say what ${method} ${url} answers`)
    const asked = { route: known[2], path: url, body: typeof request.body === 'string' ? JSON.parse(request.body) : {} }
    this.asked.push(asked)
    const reply = typeof known[3] === 'function' ? await known[3](asked) : known[3]
    if (reply instanceof Stream) return reply.open(request.signal)
    if (reply instanceof Response) return reply
    return new Response(reply === null ? null : JSON.stringify(reply), { status: reply === null ? 204 : 200 })
  }
}

/** Events that a test sends one by one. */
export class Stream {
  #to: ReadableStreamDefaultController<Uint8Array> | undefined
  closed = false

  open(signal?: AbortSignal | null): Response {
    this.closed = false
    signal?.addEventListener('abort', () => this.break())
    return new Response(new ReadableStream({ start: to => void (this.#to = to), cancel: () => void (this.closed = true) }))
  }

  async send(...frames: Frame[]): Promise<void> {
    await this.raw(frames.map(frame => `data: ${JSON.stringify(frame)}\n\n`).join(''))
  }

  async raw(text: string): Promise<void> {
    this.#to!.enqueue(new TextEncoder().encode(text))
    await settled()
  }

  async end(): Promise<void> {
    this.#to!.close()
    await settled()
  }

  break(): void {
    if (this.closed) return
    this.closed = true
    this.#to?.error(new TypeError('network error'))
  }
}

/** Until everything that is on its way has arrived. */
export async function settled(): Promise<void> {
  for (let turn = 0; turn < 12; turn++) await new Promise(resolve => setImmediate(resolve))
}

export const refusal = (status: number, kind: string, message: string) =>
  new Response(JSON.stringify({ error: { kind, message, detail: '' } }), { status })

/** A new server for every test in the file. */
export function withServer(): { readonly server: FakeServer } {
  const held = { server: new FakeServer() }
  beforeEach(() => {
    held.server = new FakeServer()
    vi.stubGlobal('fetch', held.server.answer)
  })
  afterEach(() => void vi.unstubAllGlobals())
  return held
}
