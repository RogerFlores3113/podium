import { useState } from 'react'
import { ago } from '../../core/format'
import type { Composer } from '../../core/module'
import { Dialog } from '../../ui/dialog'
import { useList } from '../../ui/list'
import { attachAgain } from './attach'
import { placeOf, useFiles } from './everywhere'
import { Mark } from './mark'

/** Every file that Podium has, for the message that is being written. */
export function EarlierFiles({ composer, onClose }: { composer: Composer; onClose(): void }) {
  const [text, setText] = useState('')
  const { files, isLooking, hasMore, error } = useFiles(text, false)
  const list = useList(files ?? [], file => {
    onClose()
    setTimeout(() => {
      // Once the window is gone. Until then it keeps the focus.
      attachAgain(file, composer)
      composer.focus()
    })
  })
  return (
    <Dialog title="Earlier files" bare className="search" onClose={onClose}>
      <input
        className="search-text"
        aria-label="Search your files"
        placeholder="Search your files"
        value={text}
        onChange={event => setText(event.target.value)}
        autoFocus // it opens because someone looks for something
        {...list.input}
      />
      <div {...list.list} aria-label="Found" className="search-list" aria-busy={isLooking}>
        {error && <p className="menu-title">{error.message}</p>}
        {!error && !isLooking && files?.length === 0 && <p className="menu-title">{text.trim() ? 'No file is called that.' : 'No file yet.'}</p>}
        {files?.map(file => (
          <div key={file.id} className="menu-item file-choice" {...list.option(file)}>
            <Mark file={file} />
            <span className="grow cut">{file.name}</span>
            <span className="note cut">{`${ago(file.created_at)} · ${placeOf(file)}`}</span>
          </div>
        ))}
        {hasMore && list.active && <p className="menu-title">There are more. Search to find them.</p>}
      </div>
    </Dialog>
  )
}
