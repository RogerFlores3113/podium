import { useLayoutEffect, useRef, type KeyboardEvent } from 'react'
import { keysFor, command } from '../../core/commands'
import { isComposing, matches } from '../../core/keys'
import { isTouch, openPanel } from '../../core/layout'
import type { Composer } from '../../core/module'
import { useSlot } from '../../core/registry'
import { useUi } from '../../core/settings'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'
import { fit } from '../../ui/fit'
import { Guard } from '../../ui/guard'
import { Icon } from '../../ui/icon'
import { MenuButton } from '../../ui/menu'
import type { LiveChat } from '../live-chat'
import { shownPairs } from '../tree'
import { takeIn, useStrayTyping } from './intake'
import { Slash, useSlash } from './slash'

/** The message box, with everything that modules put above and beside the text. */
export function ComposerView({ chat }: { chat: LiveChat }) {
  const { composer } = chat
  const field = useRef<HTMLTextAreaElement>(null)
  const blank = useStore(composer.state, now => now.blank)
  const isNew = useStore(chat.state, now => now.phase === 'new')
  const isTemporary = useStore(chat.state, now => now.chat?.temporary ?? now.start.temporary)
  const isReplying = useStore(chat.state, now => now.run !== null)
  const isStopping = useStore(chat.state, now => now.run?.stopping ?? false)
  const [enterSends] = useUi('enter_sends', true)
  const parts = useSlot('composerPart')
  const adds = useSlot('addMenu')
  const slash = useSlash(composer)
  useStrayTyping(composer)

  useLayoutEffect(() => {
    const box = field.current!
    const leave = composer.mount(box)
    fit(box)
    if (!isTouch()) box.focus({ preventScroll: true })
    return leave
  }, [composer])

  const pressed = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (isComposing(event.nativeEvent) || slash.onKeyDown(event) || event.altKey) return
    if (event.key === 'ArrowUp' && blank && !isReplying) return changeLast(chat, event)
    if (event.key === 'PageUp' || event.key === 'PageDown') return turnPage(event)
    if (event.key !== 'Enter') return
    const now = command('sendNow')
    if (now && keysFor(now).some(keys => matches(keys, event.nativeEvent))) {
      if (blank) return // then the keys belong to a tool that asks
      composer.send('now')
    } else if (event.shiftKey || event.metaKey || event.ctrlKey || !enterSends || isTouch()) return
    else if (!event.repeat) composer.send() // held down on a button that handed the focus over to here, it would send too early
    event.preventDefault()
  }

  return (
    <div className={isTemporary ? 'composer temporary' : 'composer'}>
      {parts.map(part => (
        <Guard key={part.id}>
          <part.view composer={composer} />
        </Guard>
      ))}
      <textarea
        ref={field}
        className="composer-text"
        aria-label="Message"
        placeholder={isNew ? 'Message' : 'Reply'}
        rows={1}
        enterKeyHint={isTouch() ? 'enter' : 'send'}
        onInput={event => {
          fit(event.currentTarget)
          composer.typed()
          slash.look(event.currentTarget.value)
        }}
        onKeyDown={pressed}
        onPaste={event => {
          if (takeIn(event.clipboardData, composer)) event.preventDefault()
        }}
        {...slash.input}
      />
      <Slash {...slash} />
      <div className="composer-bar">
        {adds.length > 0 && (
          <MenuButton icon="plus" label="Add" side="above" items={() => adds.filter(({ when }) => when?.() ?? true).map(({ name, icon, run }) => ({ name, icon, run: () => run(composer) }))} />
        )}
        <Buttons side="left" composer={composer} />
        <div className="grow" />
        <Buttons side="right" composer={composer} />
        {isReplying && (
          <button type="button" className="round stop" aria-label="Stop" data-tip="Stop" data-keys="Esc" disabled={isStopping} onClick={() => chat.stop()}>
            <span />
          </button>
        )}
        {(!isReplying || !blank) && (
          <button
            type="button"
            className="round send"
            aria-label={isReplying ? 'Send when the reply is done' : 'Send'}
            data-tip={isReplying ? 'Send when the reply is done' : undefined}
            disabled={blank}
            onClick={() => composer.send()}
          >
            <Icon name="send" size={17} />
          </button>
        )}
      </div>
    </div>
  )
}

function Buttons({ side, composer }: { side: 'left' | 'right'; composer: Composer }) {
  const buttons = useSlot('composerButton')
  return buttons.map(button => button.side === side && (
    <Guard key={button.id}>
      <button.view composer={composer} />
    </Guard>
  ))
}

/** Up, in an empty box: the message sent last is opened for changes. */
function changeLast(chat: LiveChat, event: KeyboardEvent): void {
  const last = shownPairs(chat.state.get()).at(-1)?.question
  if (!last) return
  event.preventDefault()
  chat.startEditing(last)
}

/** A short text has no pages of its own, so the keys turn those of the chat. */
function turnPage(event: KeyboardEvent<HTMLTextAreaElement>): void {
  const { currentTarget: field, key } = event
  const pages = field.closest('.chat')?.querySelector('.transcript-scroll')
  if (!pages || field.scrollHeight > field.clientHeight + 1) return
  event.preventDefault()
  pages.scrollBy({ top: (key === 'PageUp' ? -0.9 : 0.9) * pages.clientHeight })
}

/** How far an upload is. When all of it is out, Podium still has to look into it. */
export const wayOf = (progress: number): string => (progress < 1 ? `${Math.round(progress * 100)} %` : 'Reading…')

/** What goes along with the message. */
export function Pieces({ composer }: { composer: Composer }) {
  const pieces = useStore(composer.state, now => now.pieces)
  if (!pieces.length) return null
  return (
    <ul className="pieces" aria-label="Goes along with the message">
      {pieces.map(({ id, name, note, problem, progress, picture, panel }) => (
        <li key={id} className={problem ? 'chip bad' : 'chip'} title={problem}>
          {picture && <img src={picture} alt="" />}
          {panel ? (
            <button type="button" className="cut" onClick={() => openPanel(panel.id, panel.value)}>
              {name}
            </button>
          ) : (
            <span className="cut">{name}</span>
          )}
          <span className="muted">{problem ?? (progress === undefined ? note : wayOf(progress))}</span>
          <IconButton
            small
            icon="close"
            label={`Remove ${name}`}
            onClick={() => {
              composer.remove(id)
              composer.focus()
            }}
          />
        </li>
      ))}
    </ul>
  )
}
