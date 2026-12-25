import type { Chat } from '../api/types'
import type { Command } from '../core/module'
import { current } from './open'

/** The chat on the page, once something was said in it. A temporary one has no menu either: no list would show what became of it. */
function here(): Chat | null {
  const chat = current.get()?.state.get().chat
  return chat && !chat.temporary ? chat : null
}

/** Something to do with the chat on the page. It is only offered while there is one that it fits. */
export const onThisChat = (id: string, name: string, run: (chat: Chat) => void, fits: (chat: Chat) => boolean = () => true): Command => ({
  id,
  name,
  when: () => here() !== null && fits(here()!),
  run: () => run(here()!),
})
