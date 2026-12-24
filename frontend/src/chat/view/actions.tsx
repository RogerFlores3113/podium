import type { Message } from '../../api/types'
import type { OpenChat } from '../../core/module'
import { useSlot } from '../../core/registry'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'
import { TickButton } from '../../ui/copy'
import { Guard } from '../../ui/guard'
import { MenuButton } from '../../ui/menu'
import { Toolbar } from '../../ui/toolbar'
import { versionsOf } from '../tree'

/** The buttons under a message. The rare ones are in a menu. */
export function Actions({ chat, message, on, compared }: { chat: OpenChat; message: Message; on: 'question' | 'reply'; compared?: boolean }) {
  const fills = useSlot('messageAction').filter(item => (item.on === on || item.on === 'both') && (item.when?.(message, chat) ?? true))
  const notes = useSlot('messageNote')
  const lines = fills.filter(item => !item.icon)
  return (
    <div className="message-end">
      <Toolbar label="Message" className="message-actions">
        {!compared && <Versions chat={chat} message={message} />}
        {fills.map(
          item => item.icon && <TickButton key={item.id} small icon={item.icon} label={item.name} run={anchor => item.run(message, chat, anchor)} />,
        )}
        {lines.length > 0 && (
          <MenuButton small label="More" items={anchor => lines.map(item => ({ name: item.name, run: () => void item.run(message, chat, anchor) }))} />
        )}
      </Toolbar>
      {on === 'reply' && notes.map(note => (
        <Guard key={note.id}>
          <note.view message={message} />
        </Guard>
      ))}
    </div>
  )
}

/** Other versions of the same message: "2 of 3" between two arrows. */
function Versions({ chat, message }: { chat: OpenChat; message: Message }) {
  const children = useStore(chat.state, now => now.children)
  const all = versionsOf(chat.state.get().messages, children, message.id)
  if (all.length < 2) return null
  const at = all.indexOf(message.id)
  return (
    <>
      <IconButton small icon="left" label="Version before" disabled={at === 0} onClick={() => chat.show(all[at - 1]!)} />
      <span className="versions">
        <span className="unseen">Version </span>
        {at + 1} of {all.length}
      </span>
      <IconButton small icon="right" label="Next version" disabled={at === all.length - 1} onClick={() => chat.show(all[at + 1]!)} />
    </>
  )
}
