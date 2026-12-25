import { useState } from 'react'
import type { Chat } from '../../api/types'
import { pickUp } from '../../chat/drag'
import { chatItems } from '../../chat/menu'
import { addressOf, answering, preload, unseen } from '../../chat/open'
import { Link, usePath } from '../../core/router'
import { useStore } from '../../core/store'
import { Menu, MenuButton } from '../../ui/menu'
import { titleOf } from './actions'

/** A chat in the sidebar, with its menu on the right, also with a right click. */
export function ChatRow({ chat }: { chat: Chat }) {
  const isOpen = usePath() === addressOf(chat.id)
  const waits = useStore(answering, now => now.get(chat.id))
  const isUnseen = useStore(unseen, now => now.includes(chat.id))
  const [point, setPoint] = useState<DOMRect | null>(null)
  const state = waits ? 'Waiting for you' : waits === false ? 'Replying' : isUnseen && !isOpen ? 'New reply' : ''
  return (
    <div className="chat-row">
      <Link
        to={addressOf(chat.id)}
        className="side-row"
        aria-current={isOpen ? 'page' : undefined}
        onPointerEnter={() => preload(chat.id)}
        onDragStart={event => pickUp(chat, event.dataTransfer)}
        onContextMenu={event => {
          event.preventDefault()
          setPoint(new DOMRect(event.clientX, event.clientY, 0, 0))
        }}
      >
        <span className="cut">{titleOf(chat)}</span>
        {state && <span className={waits ? 'mark waits' : waits === false ? 'mark busy' : 'mark'} role="img" aria-label={state} data-tip={state} />}
      </Link>
      <MenuButton small label={`Menu of ${titleOf(chat)}`} items={() => chatItems([chat])} />
      {point && <Menu label="Chat" items={chatItems([chat])} anchor={point} onClose={() => setPoint(null)} />}
    </div>
  )
}
