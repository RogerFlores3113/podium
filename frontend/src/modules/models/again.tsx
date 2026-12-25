import type { Message } from '../../api/types'
import { useOffers } from '../../chat/models'
import { createOwn } from '../../core/me'
import type { OpenChat } from '../../core/module'
import { useStore } from '../../core/store'
import { ModelList } from './list'

/** The reply that another model should write as well. */
export const askingAgain = createOwn<{ message: Message; chat: OpenChat; anchor: HTMLElement } | null>(null)

export function AgainWith() {
  const asked = useStore(askingAgain)
  const { offers } = useOffers()
  if (!asked) return null
  const { message, chat, anchor } = asked
  const { connection_id, id } = message.model ?? {}
  return (
    <ModelList
      label="Try again with"
      offers={offers}
      chosen={[`${connection_id}/${id}`]}
      anchor={anchor}
      onChoose={({ ref }) => {
        askingAgain.set(null)
        chat.again(message.id, [{ model: ref, effort: null }])
      }}
      onClose={() => askingAgain.set(null)}
    />
  )
}
