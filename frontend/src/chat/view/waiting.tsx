import type { Composer } from '../../core/module'
import { useStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { Button, IconButton } from '../../ui/button'
import { dropFiles } from '../files'
import { textOf } from './question'

/** Messages that go out when the reply is done. */
export function WaitingList({ composer }: { composer: Composer }) {
  const { chat } = composer
  const waiting = useStore(chat.state, now => now.waiting)
  const isReplying = useStore(chat.state, now => now.run !== null)
  if (!waiting.length) return null
  return (
    <ul className="waiting" aria-label="Messages that wait">
      {waiting.map(({ id, parts, held }, index) => (
        <li key={id}>
          <span className="cut">{textOf(parts) || parts.map(part => ('name' in part ? part.name : '')).join(', ')}</span>
          <span className="muted">{held ? 'Not sent' : 'Sent next'}</span>
          {index === 0 && (
            <Button
              small
              onClick={() => {
                if (!isReplying) return chat.sendWaiting(id)
                const message = chat.dropWaiting(id)
                if (message) chat.send(message.parts, 'now')
              }}
            >
              {isReplying ? 'Send now' : 'Send'}
            </Button>
          )}
          <IconButton
            small
            icon="edit"
            label="Edit"
            onClick={() => {
              if (composer.restore(parts)) chat.dropWaiting(id)
              else toast('Send or clear what is in the message box first.')
            }}
          />
          <IconButton
            small
            icon="close"
            label="Remove"
            onClick={() => {
              chat.dropWaiting(id)
              dropFiles(parts)
            }}
          />
        </li>
      ))}
    </ul>
  )
}
