import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { SidebarButton } from '../../shell/sidebar'
import { Button } from '../../ui/button'
import { useDrop } from '../../ui/drop'
import { Segments } from '../../ui/fields'
import { Page } from '../../ui/page'
import { pickFiles } from '../../ui/pick'
import { filesIn } from './intake'
import { keep } from './keep'
import { ChatFiles, FileList } from './list'

const VIEWS = [
  { value: 'kept', name: 'For every chat' },
  { value: 'chats', name: 'From chats' },
] as const
/** Stays as it is while the person looks at something else. */
const view = createOwn<(typeof VIEWS)[number]['value']>('kept')

/** The library, and what belongs to single chats. */
export function FilesPage() {
  const shown = useStore(view)
  const add = (files: File[]) => {
    if (!files.length) return
    keep(files, null)
    view.set('kept') // where they are listed from now on
  }
  const drop = useDrop(data => add(filesIn(data)))
  return (
    <div className="files-place whole" {...drop.events}>
      <header className="bar">
        <SidebarButton />
      </header>
      <Page
        title="Files"
        action={
          <Button kind="primary" onClick={() => void pickFiles({ multiple: true }).then(add)}>
            Add files
          </Button>
        }
      >
        <Segments label="Which files" value={shown} options={VIEWS} onChange={value => view.set(value)} />
        {shown === 'kept' ? <FileList project={null} nothing="Every chat can look things up in the files you keep here." /> : <ChatFiles />}
      </Page>
      {drop.isOver && <div className="drop">Drop them here</div>}
    </div>
  )
}
