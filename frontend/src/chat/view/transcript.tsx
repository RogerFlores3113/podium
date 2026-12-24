import { memo, startTransition, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { OpenChat } from '../../core/module'
import { useSlot } from '../../core/registry'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'
import { Guard } from '../../ui/guard'
import { Problem } from '../../ui/page'
import { follow, type Follow } from '../follow'
import { shownPairs, type Pair } from '../tree'
import { Question } from './question'
import { Reply } from './reply'

/** The newest pairs are there at once, the others a moment later while the browser has nothing else to do. */
const AT_ONCE = 15
const PER_STEP = 20
/** The gap between the top of the window and the message that was just sent. */
const ABOVE = 12
const MARKED_MS = 2200
/** Without this, adding older messages above would push the text away that is being read. */
const canGrowUpwards = typeof CSS !== 'undefined' && CSS.supports?.('overflow-anchor', 'auto')

/** Where someone was reading when they left a chat. Nothing is kept for those who were at the end. */
const places = new WeakMap<OpenChat, { id: string; offset: number }>()

const NOBODY: readonly string[] = []

/** The messages of the branch that is shown. `target` is one to go to, for example from a search. */
export function Transcript({ chat, target }: { chat: OpenChat; target: string | null }) {
  const pairs = useStore(chat.state, shownPairs)
  const asked = useStore(chat.state, now => now.asked)
  const [grown, setGrown] = useState(() => (canGrowUpwards ? Math.max(AT_ONCE, upTo(pairs, places.get(chat)?.id)) : Infinity))
  const count = Math.max(grown, upTo(pairs, target))
  useEffect(() => {
    if (count >= pairs.length) return
    return whenIdle(() => startTransition(() => setGrown(count + PER_STEP < pairs.length ? count + PER_STEP : Infinity)))
  }, [count, pairs.length])

  const scroller = useRef<HTMLDivElement>(null)
  const steering = useRef<Follow>(null)
  const [atEnd, setAtEnd] = useState(true)

  useLayoutEffect(() => {
    const box = scroller.current!
    const column = box.firstElementChild as HTMLElement
    const steer = follow(box, column, setAtEnd, () => column.lastElementChild?.lastElementChild ?? null)
    steering.current = steer
    const place = places.get(chat)
    const row = rowOf(box, place?.id)
    // Replies side by side are read from their top: at the end there may be only one of them.
    const beside = column.querySelector<HTMLElement>(':scope > [data-turn]:last-child')
    if (row) steer.stay(box.scrollTop + topOf(box, row) - place!.offset)
    else if (beside) steer.stay(box.scrollTop + topOf(box, beside))
    else steer.toEnd()
    return () => {
      steer.stop()
      const isAtEnd = box.scrollHeight - box.scrollTop - box.clientHeight < ABOVE
      const first = [...box.querySelectorAll<HTMLElement>('[data-id]')].find(message => topOf(box, message) + message.offsetHeight > 0)
      if (isAtEnd || !first) places.delete(chat)
      else places.set(chat, { id: first.dataset.id!, offset: topOf(box, first) })
    }
  }, [chat])

  // What was just sent goes to the top, and the reply grows below it without moving anything.
  useLayoutEffect(() => {
    const box = scroller.current!
    const row = rowOf(box, asked)
    if (row) steering.current!.stay(box.scrollTop + topOf(box, row) - ABOVE)
  }, [asked])

  const isTargetHere = upTo(pairs, target) > 0
  useLayoutEffect(() => {
    const box = scroller.current!
    const row = isTargetHere && rowOf(box, target)
    if (!row) return
    steering.current!.stay(box.scrollTop + topOf(box, row) - box.clientHeight / 5)
    row.classList.add('marked')
    const timer = setTimeout(() => row.classList.remove('marked'), MARKED_MS)
    return () => clearTimeout(timer)
  }, [target, isTargetHere])

  return (
    <div className="transcript">
      <div className="transcript-scroll" ref={scroller}>
        <div className="column">
          {pairs.slice(-count).map(({ question, reply }) => (
            <PairView key={question ?? reply} chat={chat} question={question} reply={reply} isAsked={question !== null && question === asked} />
          ))}
        </div>
      </div>
      {!atEnd && (
        <div className="to-end">
          <IconButton icon="end" label="Go to the end" onClick={() => steering.current!.toEnd()} />
        </div>
      )}
    </div>
  )
}

/** How many pairs, counted from the end, are needed for this message to be there. 0 when it is not on the branch. */
function upTo(pairs: Pair[], id: string | null | undefined): number {
  const at = id ? pairs.findIndex(pair => pair.question === id || pair.reply === id) : -1
  return at < 0 ? 0 : pairs.length - at
}

const rowOf = (box: HTMLElement, id: string | null | undefined) => (id ? box.querySelector<HTMLElement>(`[data-id="${id}"]`) : null)
const topOf = (box: HTMLElement, row: HTMLElement) => row.getBoundingClientRect().top - box.getBoundingClientRect().top

const PairView = memo(function PairView({ chat, question, reply, isAsked }: { chat: OpenChat; question: string | null; reply: string | null; isAsked: boolean }) {
  const replies = useStore(chat.state, now => (question ? now.children.get(question) : undefined)) ?? NOBODY
  const turn = useMemo(() => (question ? { chat, question, replies } : null), [chat, question, replies])
  const fill = useSlot('turn').find(item => turn && item.when(turn))
  const broken = <Problem error="This message could not be shown." />
  const plain = reply && (
    <Guard key={reply} fallback={broken}>
      <Reply chat={chat} id={reply} />
    </Guard>
  )
  return (
    <section className={isAsked ? 'pair asked' : 'pair'} data-turn={fill?.id}>
      {question && (
        <Guard fallback={broken}>
          <Question chat={chat} id={question} />
        </Guard>
      )}
      {fill && turn ? (
        <Guard fallback={plain}>
          <fill.view turn={turn} />
        </Guard>
      ) : (
        plain
      )}
    </section>
  )
})

function whenIdle(work: () => void): () => void {
  if (typeof requestIdleCallback === 'undefined') {
    const timer = setTimeout(work, 50)
    return () => clearTimeout(timer)
  }
  const id = requestIdleCallback(work, { timeout: 100 })
  return () => cancelIdleCallback(id)
}
