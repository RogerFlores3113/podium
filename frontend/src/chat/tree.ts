// A chat is a tree: every edit and every other try is a branch, and nothing is ever lost.
import type { Message } from '../api/types'

export type Messages = ReadonlyMap<string, Message>
export type Children = ReadonlyMap<string, readonly string[]>

const FIRST = '' // the parent of the first messages

export function childrenOf(messages: Iterable<Message>): Children {
  const children = new Map<string, string[]>()
  for (const { id, parent_id } of messages) {
    const siblings = children.get(parent_id ?? FIRST)
    if (siblings) siblings.push(id)
    else children.set(parent_id ?? FIRST, [id])
  }
  return children
}

/** The branch that ends with this message, first message first. */
export function pathTo(messages: Messages, leaf: string | null): string[] {
  const path: string[] = []
  for (let message = messages.get(leaf ?? ''); message; message = messages.get(message.parent_id ?? '')) path.push(message.id)
  return path.toReversed()
}

/** What stands in the same place in other branches, this message included. */
export function versionsOf(messages: Messages, children: Children, id: string): readonly string[] {
  return children.get(messages.get(id)?.parent_id ?? FIRST) ?? [id]
}

/** Where the branch through this message ends. On the way it takes the newest turn each time. */
export function leafBelow(children: Children, id: string): string {
  for (;;) {
    const next = children.get(id)?.at(-1)
    if (!next) return id
    id = next
  }
}
