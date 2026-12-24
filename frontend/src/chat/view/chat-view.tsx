import { useEffect, useState, type DragEvent } from 'react'
import { chatItems } from '../menu'
import type { OpenChat } from '../../core/module'
import { slot, useSlot } from '../../core/registry'
import { Link, useQueryValue } from '../../core/router'
import { useStore } from '../../core/store'
import { SidebarButton } from '../../shell/sidebar'
import { Guard } from '../../ui/guard'
import { MenuButton } from '../../ui/menu'
import { Nothing, Problem } from '../../ui/page'
import type { LiveChat } from '../live-chat'
import { useOffers } from '../models'
import { current, seen } from '../open'
import { asking } from './asking'
import { ComposerView } from './composer'
import { Transcript } from './transcript'

/** A chat, from its first empty page on. The message box stays the same one all the time. */
export function ChatView({ chat }: { chat: LiveChat }) {
  const phase = useStore(chat.state, now => now.phase)
  const problem = useStore(chat.state, now => now.problem)
  const target = useQueryValue('m')
  const { offers, loading } = useOffers()
  const firstRun = useSlot('firstRun')
  const drop = useDrop(chat)

  useEffect(() => {
    current.set(chat)
    const leave = chat.attach()
    return () => {
      current.set(null)
      leave()
    }
  }, [chat])
  useEffect(() => chat.composer.settle(offers), [chat, offers])
  useEffect(() => {
    const look = () => document.hidden || seen(chat.id)
    look()
    document.addEventListener('visibilitychange', look)
    return () => document.removeEventListener('visibilitychange', look)
  }, [chat])
  // A message that a search found can be on another branch than the one shown last.
  useEffect(() => {
    if (target && phase === 'ready') show(chat, target)
  }, [chat, target, phase])

  const isLost = phase === 'gone' || (phase === 'failed' && problem)
  const needsModel = phase === 'new' && !loading && !offers.length && firstRun.length > 0
  return (
    <div className="chat" data-phase={phase} {...drop.events}>
      <ChatBar chat={chat} />
      {phase === 'gone' && (
        <div className="chat-lost">
          <Nothing action={<Link to="/">New chat</Link>}>This chat does not exist any more.</Nothing>
        </div>
      )}
      {phase === 'failed' && problem && (
        <div className="chat-lost">
          <Problem error={problem} again={() => void chat.load()} />
        </div>
      )}
      {needsModel && firstRun.map(fill => <fill.view key={fill.id} />)}
      {phase === 'new' && !needsModel && <Welcome chat={chat} />}
      {phase === 'loading' && <p className="chat-loading">Loading…</p>}
      {phase === 'ready' && <Transcript chat={chat} target={target} />}
      {!isLost && !needsModel && (
        <div className="dock">
          <Trouble chat={chat} />
          <ComposerView chat={chat} />
        </div>
      )}
      <Voice chat={chat} />
      {drop.isOver && <div className="drop">Drop it here</div>}
    </div>
  )
}

function show(chat: OpenChat, message: string): void {
  const { messages, leaf } = chat.state.get()
  for (let id = leaf; id; id = messages.get(id)?.parent_id ?? null) if (id === message) return
  if (messages.has(message)) chat.show(message)
}

function Welcome({ chat }: { chat: OpenChat }) {
  const isTemporary = useStore(chat.state, now => now.start.temporary)
  return (
    <div className="welcome">
      <h1>{isTemporary ? 'Temporary chat' : 'What are we working on?'}</h1>
      {isTemporary && <p className="muted">It is not saved, and nothing in it is remembered.</p>}
    </div>
  )
}

function ChatBar({ chat }: { chat: OpenChat }) {
  const info = useStore(chat.state, now => now.chat)
  const fills = useSlot('chatHeader')
  const title = info ? (info.title ?? 'New chat') : ''
  useEffect(() => {
    document.title = title ? `${title} · Podium` : 'Podium'
    return () => void (document.title = 'Podium')
  }, [title])
  return (
    <header className="bar">
      <SidebarButton />
      <div className="grow">{title && <h1 className="bar-title cut">{title}</h1>}</div>
      {fills.map(fill => (
        <Guard key={fill.id}>
          <fill.view chat={chat} />
        </Guard>
      ))}
      {info && !info.temporary && <MenuButton label="Chat" align="end" items={() => chatItems([info])} />}
    </header>
  )
}

/** Why the last message was not sent, right above the box it went back to. */
function Trouble({ chat }: { chat: LiveChat }) {
  const problem = useStore(chat.state, now => now.problem)
  const isLost = useStore(chat.state, now => now.run?.lost ?? false)
  if (isLost) {
    return (
      <p className="notice" role="status">
        The connection was lost. Trying again…
      </p>
    )
  }
  return problem && <Problem error={problem} />
}

/** For screen readers: that a reply is being written and how it ended, never the reply itself. */
function Voice({ chat }: { chat: OpenChat }) {
  const now = useStore(chat.state, state => {
    if (asking(state)) return 'A tool asks to run'
    if (state.run) return 'Podium is replying'
    const last = state.asked && state.leaf ? state.messages.get(state.leaf) : undefined
    return last?.role === 'assistant' ? ENDS[last.status] : ''
  })
  return (
    <p className="unseen" role="status">
      {now}
    </p>
  )
}

const ENDS = { running: '', complete: 'Reply finished', stopped: 'The reply was stopped', error: 'The reply failed', interrupted: 'The reply was interrupted' }

/** Files can be dropped anywhere on the chat. */
function useDrop({ composer }: OpenChat) {
  const [isOver, setOver] = useState(false)
  const isOurs = (event: DragEvent) => slot('intake').length > 0 && event.dataTransfer.types.includes('Files')
  return {
    isOver,
    events: {
      onDragOver(event: DragEvent) {
        if (!isOurs(event)) return
        event.preventDefault()
        setOver(true)
      },
      onDragLeave(event: DragEvent) {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false)
      },
      onDrop(event: DragEvent) {
        setOver(false)
        if (!isOurs(event)) return
        event.preventDefault()
        slot('intake').some(intake => intake.take(event.dataTransfer, composer))
      },
    },
  }
}
