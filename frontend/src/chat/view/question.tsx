import { memo, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react'
import type { UserPart } from '../../api/types'
import { isComposing } from '../../core/keys'
import type { Editing, OpenChat } from '../../core/module'
import { useUi } from '../../core/settings'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { fit } from '../../ui/fit'
import { Actions } from './actions'
import { PartView } from './parts'

const LONG_TEXT = 1400
const LONG_LINES = 16

export const Question = memo(function Question({ chat, id }: { chat: OpenChat; id: string }) {
  const message = useStore(chat.state, now => now.messages.get(id))
  const editing = useStore(chat.state, now => (now.editing?.id === id ? now.editing : null))
  if (!message) return null
  const pieces = message.parts.filter(part => part.type !== 'text')
  const text = textOf(message.parts as UserPart[])
  return (
    <article className="message question" data-id={id}>
      <h2 className="unseen">You</h2>
      {pieces.length > 0 && (
        <div className="pieces">
          {pieces.map((part, index) => (
            <PartView key={index} part={part} message={message} isLive={false} />
          ))}
        </div>
      )}
      {editing ? <Edit chat={chat} editing={editing} /> : text && <Bubble text={text} />}
      {!editing && <Actions chat={chat} message={message} on="question" />}
    </article>
  )
})

/** What a person wrote is shown as they wrote it. */
function Bubble({ text }: { text: string }) {
  const [isWhole, setWhole] = useState(false)
  const isLong = text.length > LONG_TEXT || text.split('\n').length > LONG_LINES
  return (
    <div className="bubble">
      <div className={isLong && !isWhole ? 'bubble-text folded' : 'bubble-text'}>{text}</div>
      {isLong && (
        <button type="button" className="bubble-more" aria-expanded={isWhole} onClick={() => setWhole(!isWhole)}>
          {isWhole ? 'Show less' : 'Show all'}
        </button>
      )}
    </div>
  )
}

function Edit({ chat, editing }: { chat: OpenChat; editing: Editing }) {
  const field = useRef<HTMLTextAreaElement>(null)
  const [enterSends] = useUi('enter_sends', true)
  const pieces = editing.parts.filter(part => part.type !== 'text')
  const partsOf = (text: string): UserPart[] => (text ? [...pieces, { type: 'text', text, step: 0 }] : pieces)
  useLayoutEffect(() => {
    const box = field.current!
    fit(box)
    box.focus()
    box.setSelectionRange(box.value.length, box.value.length)
  }, [])
  const leave = () => {
    chat.startEditing(null)
    chat.composer.focus()
  }
  const send = () => {
    const parts = partsOf(field.current!.value.trim())
    if (parts.length) chat.edit(editing.id, parts)
  }
  const pressed = (event: KeyboardEvent) => {
    if (isComposing(event.nativeEvent)) return
    const wanted = event.metaKey || event.ctrlKey || (enterSends && !event.shiftKey && !matchMedia('(pointer: coarse)').matches)
    if (event.key === 'Escape') leave()
    else if (event.key === 'Enter' && wanted) send()
    else return
    event.preventDefault()
  }
  return (
    <div className="edit">
      <textarea
        ref={field}
        className="composer-text"
        aria-label="Your message"
        defaultValue={textOf(editing.parts)}
        rows={1}
        onInput={event => {
          fit(event.currentTarget)
          const parts = partsOf(event.currentTarget.value)
          chat.state.set(now => ({ ...now, editing: { id: editing.id, parts } })) // still there after a look at another page
        }}
        onKeyDown={pressed}
      />
      <div className="edit-end">
        <Button small onClick={leave}>
          Cancel
        </Button>
        <Button small kind="primary" onClick={send}>
          Send
        </Button>
      </div>
    </div>
  )
}

export const textOf = (parts: UserPart[]): string => parts.map(part => (part.type === 'text' ? part.text : '')).join('')
