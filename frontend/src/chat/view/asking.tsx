import { useEffect, useState } from 'react'
import type { Decision, ToolPart } from '../../api/types'
import { command, keysFor } from '../../core/commands'
import { shown } from '../../core/keys'
import { isTouch } from '../../core/layout'
import type { ChatState, Composer, OpenChat } from '../../core/module'
import { useSlot } from '../../core/registry'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { MenuButton } from '../../ui/menu'
import { lineOf } from '../steps'
import { Sent } from './steps'

/** The first tool that waits for the person, as "message/place", so that it can be compared. */
export function asking({ run, messages }: ChatState): string | null {
  for (const id of run?.replies ?? []) {
    const at = messages.get(id)?.parts.findIndex(part => part.type === 'tool' && part.status === 'approval') ?? -1
    if (at >= 0) return `${id}/${at}`
  }
  return null
}

const NOTICED_MS = 400
let shownLast = { wanted: '', since: 0 }

/** A click or a key can still have been meant for the question before. It may decline this one, but not allow it. */
const isTooFast = (wanted: string, decision: Decision): boolean =>
  decision !== 'deny' && (shownLast.wanted !== wanted || Date.now() - shownLast.since < NOTICED_MS)

/** Allows or declines what is asked. */
export async function decide(chat: OpenChat, decision: Decision, wanted = asking(chat.state.get())): Promise<void> {
  if (!wanted || isTooFast(wanted, decision)) return
  const [id, at] = wanted.split('/') as [string, string]
  await chat.answer(id, Number(at), decision)
}

/** A tool that wants to do something asks here, always in the same place, and shows exactly what it would send. */
export function Asking({ composer: { chat } }: { composer: Composer }) {
  const wanted = useStore(chat.state, asking)
  if (!wanted) return null
  return <Card key={wanted} chat={chat} wanted={wanted} />
}

function Card({ chat, wanted }: { chat: OpenChat; wanted: string }) {
  const [id, at] = wanted.split('/') as [string, string]
  const part = useStore(chat.state, now => now.messages.get(id)?.parts[Number(at)] as ToolPart | undefined)
  const view = useSlot('toolView').find(fill => part && fill.tools.includes(part.name))
  const [busy, setBusy] = useState(false)
  useEffect(() => void (shownLast = { wanted, since: Date.now() }), [wanted])
  if (!part) return null
  const answer = async (decision: Decision) => {
    setBusy(true)
    if (!isTouch()) chat.composer.focus() // the button goes away
    await decide(chat, decision, wanted)
    setBusy(false)
  }
  const allow = command('allowOnce')
  const keys = allow && keysFor(allow)[0]
  return (
    <section className="asking" role="group" aria-label="A tool asks">
      <p>
        <strong>{part.title || part.name}</strong>
        {part.server ? ` from ${part.server.name} wants to run.` : ' wants to run.'}
        {view && lineOf(part).note && <span className="muted"> {lineOf(part).note}</span>}
      </p>
      {part.why && <p className="asking-why">{part.why}</p>}
      <div className="asking-sent">
        <Sent input={part.input} />
      </div>
      <div className="asking-end">
        <Button small kind="primary" disabled={busy} onClick={() => answer('allow')}>
          Allow once
          {keys && <kbd>{shown(keys)}</kbd>}
        </Button>
        {part.can_allow_always ? (
          <Button small disabled={busy} onClick={() => answer('always')}>
            Always allow
          </Button>
        ) : (
          <Button small disabled={busy} onClick={() => answer('chat')}>
            Allow in this chat
          </Button>
        )}
        <Button small disabled={busy} onClick={() => answer('deny')}>
          Decline
        </Button>
        {part.can_allow_always && <MenuButton small label="More" items={() => [{ name: 'Allow in this chat', run: () => void answer('chat') }]} />}
      </div>
    </section>
  )
}
