import type { OpenChat } from '../../core/module'
import { useStore } from '../../core/store'
import { Button, IconButton } from '../../ui/button'

/** A new chat can be made temporary, and a temporary one can be kept. */
export function Temporary({ chat }: { chat: OpenChat }) {
  const isNew = useStore(chat.state, now => now.phase === 'new')
  const isTemporary = useStore(chat.state, now => now.chat?.temporary ?? now.start.temporary)
  if (isNew) return <IconButton icon="eye" label="Temporary chat" aria-pressed={isTemporary} onClick={() => void chat.change({ temporary: !isTemporary })} />
  if (!isTemporary) return null
  return (
    <>
      <span className="muted small">Temporary chat</span>
      <Button small onClick={() => void chat.change({ temporary: false })}>
        Keep this chat
      </Button>
    </>
  )
}
