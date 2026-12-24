import { useEffect, useMemo, useRef, useState } from 'react'
import type { LiveChat } from '../../chat/live-chat'
import { current } from '../../chat/open'
import { shownPairs } from '../../chat/tree'
import { openPanel } from '../../core/layout'
import type { ChatState } from '../../core/module'
import { useStore } from '../../core/store'
import { Lines } from '../../markdown/code'
import { Markdown } from '../../markdown/render'
import { PanelHead } from '../../shell/panel'
import { IconButton } from '../../ui/button'
import { copyText } from '../../ui/copy'
import { Segments } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { saveText } from '../../ui/save'
import { fileNameOf, kindOf, titleOf, writtenIn, type Written } from './written'
import { pageWith, RunningPage } from './page'

/** Something a model wrote, beside the chat it is from. */
export function PreviewPanel({ value }: { value: unknown }) {
  const chat = useStore(current)
  const written = value as Written
  return chat ? <InChat chat={chat} written={written} /> : <Shown written={written} />
}

/** The chat may hold several of them. When the newest is shown and a newer one is finished, that one takes its place. */
function InChat({ chat, written }: { chat: LiveChat; written: Written }) {
  const replies = useStore(chat.state, finishedReplies)
  const all = useMemo(() => {
    const { messages } = chat.state.get()
    return replies.split(' ').flatMap(id => (messages.has(id) ? writtenIn(messages.get(id)!) : []))
  }, [chat, replies])
  const kind = kindOf(written)
  const alike = useMemo(() => all.filter(one => kindOf(one) === kind), [all, kind])
  const at = alike.findLastIndex(one => one.text === written.text && one.language === written.language)
  const before = useRef(alike)
  useEffect(() => {
    const wasNewest = before.current.at(-1)?.text === written.text
    const newest = alike.at(-1)
    if (wasNewest && newest && alike.length > before.current.length) openPanel('preview', newest)
    before.current = alike
  }, [alike, written])
  return <Shown written={written} at={at} all={alike} />
}

/** Their ids as one text, which is the same for as long as they are the same. */
function finishedReplies(now: ChatState): string {
  const isDone = (id: string | null): id is string => id !== null && now.messages.get(id)?.status !== 'running'
  return shownPairs(now)
    .map(({ reply }) => reply)
    .filter(isDone)
    .join(' ')
}

type Look = 'itself' | 'code'

function Shown({ written, at = -1, all = [] }: { written: Written; at?: number; all?: readonly Written[] }) {
  const [look, setLook] = useState<Look>('itself')
  const [runs, setRuns] = useState(0)
  const kind = kindOf(written)
  const title = useMemo(() => titleOf(written), [written])
  const several = at >= 0 && all.length > 1
  return (
    <>
      <PanelHead title={title} note={several ? `${at + 1} of ${all.length} in this chat` : undefined}>
        {several && (
          <>
            <IconButton icon="left" label="The one before" disabled={at === 0} onClick={() => openPanel('preview', all[at - 1])} />
            <IconButton icon="right" label="The next one" disabled={at === all.length - 1} onClick={() => openPanel('preview', all[at + 1])} />
          </>
        )}
        {kind !== 'code' && (
          <Segments<Look>
            label="Show"
            value={look}
            onChange={setLook}
            options={[
              { value: 'itself', name: 'Preview' },
              { value: 'code', name: 'Code' },
            ]}
          />
        )}
        <MenuButton
          label="More"
          align="end"
          items={() => [
            { name: 'Copy the code', run: () => void copyText(written.text) },
            { name: 'Download', run: () => saveText(fileNameOf(written), written.text) },
            ...(kind === 'page' ? [{ name: 'Run it again', run: () => setRuns(now => now + 1) }] : []),
          ]}
        />
      </PanelHead>
      {kind === 'code' || look === 'code' ? (
        <div className="panel-body">
          <div className="code bare">
            <Lines code={{ ...written, open: false }} />
          </div>
        </div>
      ) : kind === 'document' ? (
        <div className="panel-body">
          <Markdown text={written.text} />
        </div>
      ) : (
        <RunningPage key={`${runs}${written.text}`} title={title} html={kind === 'drawing' ? pageWith(written.text) : written.text} />
      )}
    </>
  )
}
