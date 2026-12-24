import { useState, type KeyboardEvent } from 'react'
import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { Dialog } from '../../ui/dialog'
import { useList } from '../../ui/list'
import { useGroups, type Line } from './find'

export const isSearching = createOwn(false)

export function SearchWindow() {
  return useStore(isSearching) ? <Search onClose={() => isSearching.set(false)} /> : null
}

function Search({ onClose }: { onClose(): void }) {
  const [text, setText] = useState('')
  const { groups, searching } = useGroups(text)
  const choose = (line: Line, event: KeyboardEvent | null) => {
    onClose()
    if (line.to && (event?.metaKey || event?.ctrlKey)) window.open(line.to, '_blank', 'noopener')
    else line.run()
  }
  const list = useList(groups.flatMap(group => group.lines), choose)
  const isNothing = !searching && text.trim().length > 1 && groups.length === 1
  return (
    <Dialog title="Search" bare className="search" onClose={onClose}>
      <input
        className="search-text"
        aria-label="Search chats and actions"
        placeholder="Search chats and actions"
        value={text}
        onChange={event => setText(event.target.value)}
        autoFocus // it opens because someone wants to type
        {...list.input}
      />
      <div {...list.list} aria-label="Found" className="search-list" aria-busy={searching}>
        {isNothing && <p className="menu-title">No chat has these words.</p>}
        {groups.map(group => (
          <div key={group.name} role="group" aria-label={group.name}>
            <div className="menu-title" role="presentation">
              {group.name}
            </div>
            {group.lines.map(line => (
              <div key={line.id} className="menu-item" {...list.option(line)}>
                <span className="grow">
                  <span className="cut">{line.name}</span>
                  {line.snippet && <Snippet text={line.snippet} />}
                </span>
                {line.note && <span className="note">{line.note}</span>}
              </div>
            ))}
          </div>
        ))}
      </div>
    </Dialog>
  )
}

/** The words that were searched for are marked. */
function Snippet({ text }: { text: string }) {
  return (
    <span className="search-snippet cut">
      {text.split('\x02').map((piece, index) => {
        const [found, rest] = index ? piece.split('\x03') : [undefined, piece]
        return (
          <span key={index}>
            {found && <mark>{found}</mark>}
            {rest}
          </span>
        )
      })}
    </span>
  )
}
