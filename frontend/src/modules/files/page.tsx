import { SidebarButton } from '../../shell/sidebar'
import { Button } from '../../ui/button'
import { useDrop } from '../../ui/drop'
import { Page } from '../../ui/page'
import { filesIn } from './intake'
import { keep } from './keep'
import { addTo, FileList } from './list'

/** The library: files that do not belong to one chat. */
export function FilesPage() {
  const drop = useDrop(data => keep(filesIn(data), null))
  return (
    <div className="files-place whole" {...drop.events}>
      <header className="bar">
        <SidebarButton />
      </header>
      <Page
        title="Files"
        action={
          <Button kind="primary" onClick={() => void addTo(null)}>
            Add files
          </Button>
        }
      >
        <FileList project={null} nothing="Every chat can look things up in the files you keep here." />
      </Page>
      {drop.isOver && <div className="drop">Drop them here</div>}
    </div>
  )
}
