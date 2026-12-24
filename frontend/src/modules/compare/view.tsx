import type { CSSProperties } from 'react'
import { choiceOf, keyOf, useOffers } from '../../chat/models'
import { shownPairs } from '../../chat/tree'
import { Reply } from '../../chat/view/reply'
import type { OpenChat, Turn } from '../../core/module'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { columnsOf } from './columns'

/** Replies side by side, until the chat goes on from one of them. */
export function Comparison({ turn: { chat, question, replies } }: { turn: Turn }) {
  const shown = useStore(chat.state, now => shownPairs(now).find(pair => pair.question === question)?.reply)
  const isLast = useStore(chat.state, now => now.leaf === shown)
  const columns = columnsOf(chat.state.get().messages, replies)
  if (!shown) return null
  if (!isLast || !columns.includes(shown)) return <Reply chat={chat} id={shown} />
  return (
    <div className="compare" style={{ '--count': columns.length } as CSSProperties}>
      {columns.map(id => (
        <Column key={id} chat={chat} id={id} isNext={id === shown} />
      ))}
    </div>
  )
}

/** With `isNext`, the next message is an answer to this reply. */
function Column({ chat, id, isNext }: { chat: OpenChat; id: string; isNext: boolean }) {
  const message = useStore(chat.state, now => now.messages.get(id))!
  const { composer } = chat
  const models = useStore(composer.state, now => now.models)
  const { offers } = useOffers()
  const name = message.model?.name || 'Reply'
  const choice = choiceOf(message, offers)
  const isOnly = !choice || (models.length === 1 && keyOf(models[0]!.model) === keyOf(choice.model))
  const goOn = () => {
    chat.show(id)
    if (choice) composer.choose([choice])
    composer.focus()
  }
  return (
    <section className="compare-one" aria-label={name} aria-current={isNext}>
      <header>
        <strong className="cut">{name}</strong>
        {isNext && isOnly ? (
          <span className="muted small">The chat goes on from here</span>
        ) : (
          <Button small aria-label={`Go on with ${name}`} onClick={goOn}>
            Go on with this
          </Button>
        )}
      </header>
      <Reply chat={chat} id={id} compared />
    </section>
  )
}
