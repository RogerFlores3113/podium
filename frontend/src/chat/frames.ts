// What the server says while replies are made, and what it does to the messages.
import { ApiError } from '../api/client'
import type { FrameOut } from '../api/schema'
import type { Message, Part } from '../api/types'
import { childrenOf, type Children, type Messages } from './tree'

export type Frame = FrameOut

/** The server says something at least every 15 seconds. After this long without a word the line is dead. */
const SILENT_MS = 45_000

/** Reads server-sent events. Ends when the server ends them, and throws an "offline" ApiError when the line breaks. */
export async function* readFrames(response: Response): AsyncGenerator<Frame> {
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader()
  let rest = ''
  try {
    for (;;) {
      const { done, value } = await within(SILENT_MS, reader.read()).catch(() => {
        throw new ApiError(0, 'offline', 'The connection to Podium was lost.')
      })
      if (done) return
      const events = (rest + value).split('\n\n')
      rest = events.pop()!
      for (const event of events) {
        if (event.startsWith('data: ')) yield JSON.parse(event.slice(6)) as Frame
      }
    }
  } finally {
    reader.cancel().catch(() => {}) // broken already
  }
}

async function within<T>(ms: number, wanted: Promise<T>): Promise<T> {
  let timer = 0
  const late = new Promise<never>((_, refuse) => {
    timer = window.setTimeout(refuse, ms)
  })
  try {
    return await Promise.race([wanted, late])
  } finally {
    clearTimeout(timer)
  }
}

export interface Tree {
  messages: Messages
  children: Children
}

/** Adds messages, or puts newer versions in place of old ones. */
export function withMessages({ messages, children }: Tree, changed: Iterable<Message>): Tree {
  const next = new Map(messages)
  for (const message of changed) next.set(message.id, message)
  return { messages: next, children: next.size === messages.size ? children : childrenOf(next.values()) }
}

export function withoutMessages({ messages, children }: Tree, ids: Iterable<string>): Tree {
  const next = new Map(messages)
  for (const id of ids) next.delete(id)
  return { messages: next, children: next.size === messages.size ? children : childrenOf(next.values()) }
}

export function withPart(tree: Tree, id: string, index: number, part: Part): Tree {
  const message = tree.messages.get(id)
  if (!message) return tree
  const parts = [...message.parts]
  parts[index] = part
  return withMessages(tree, [{ ...message, parts }])
}

export function withText(tree: Tree, id: string, index: number, text: string): Tree {
  const part = tree.messages.get(id)?.parts[index]
  if (part?.type !== 'text' && part?.type !== 'reasoning') return tree
  return withPart(tree, id, index, { ...part, text: part.text + text })
}
