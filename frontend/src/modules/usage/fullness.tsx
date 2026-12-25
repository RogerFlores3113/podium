import { keyOf, nameOf, useOffers } from '../../chat/models'
import type { ChatState, Composer } from '../../core/module'
import { useStore } from '../../core/store'

const WORTH_TELLING = 0.5

/** Tokens the last model held at its end, which the next message adds to. */
function held({ leaf, messages }: ChatState): number {
  for (let at = leaf ? messages.get(leaf) : undefined; at; at = at.parent_id ? messages.get(at.parent_id) : undefined) {
    if (at.usage) return at.usage.context
  }
  return 0
}

/** Quiet until the chat fills half of what the chosen model can read at once. */
export function Fullness({ composer }: { composer: Composer }) {
  const { offers } = useOffers()
  const choice = useStore(composer.state, now => now.models[0])
  const tokens = useStore(composer.chat.state, held)
  const info = choice && offers.find(offer => offer.key === keyOf(choice.model))?.info
  if (!info?.context || tokens < info.context * WORTH_TELLING) return null
  const part = Math.min(100, Math.round((100 * tokens) / info.context))
  const after = part < 100 ? 'Once it is full, the oldest messages are left out.' : 'The oldest messages are left out.'
  return (
    <span className="muted small" data-tip={`This chat fills ${part}% of what ${nameOf(info)} can read at once. ${after} A new chat costs less.`}>
      {part}% full
    </span>
  )
}
