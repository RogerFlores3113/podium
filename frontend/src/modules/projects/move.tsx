import { useData } from '../../api/data'
import type { FileOut } from '../../api/schema'
import type { Chat } from '../../api/types'
import { many } from '../../core/format'
import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { Problem, Rows } from '../../ui/page'
import { create, moveChats, moveFile } from './actions'

interface Moving {
  title: string
  /** The projects they are in now. */
  from: (string | null)[]
  /** What it is called to be in no project. Not offered without a name. */
  outside?: string
  to(project: string | null): void
}

/** What is looking for a project. */
export const moving = createOwn<Moving | null>(null)

export function offerProjects(chats: Chat[]): void {
  moving.set({
    title: chats.length === 1 ? 'Move to a project' : `Move ${many(chats.length, 'chat')} to a project`,
    from: chats.map(chat => chat.project_id),
    outside: 'No project',
    to: project => void moveChats(chats.map(({ id }) => id), project),
  })
}

export function offerProjectsTo(file: FileOut): void {
  moving.set({ title: 'Move to a project', from: [file.project_id], to: project => void moveFile(file.id, project) })
}

export function MoveDialog() {
  const what = useStore(moving)
  return what && <Move what={what} onClose={() => moving.set(null)} />
}

function Move({ what: { title, from, outside, to }, onClose }: { what: Moving; onClose(): void }) {
  const { data, error, again } = useData('GET /projects')
  const isHere = (project: string) => from.every(one => one === project)
  const move = (project: string | null) => {
    onClose()
    to(project)
  }
  return (
    <Dialog
      title={title}
      onClose={onClose}
      actions={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            kind={data?.length === 0 ? 'primary' : 'plain'}
            onClick={() => {
              onClose()
              void create(project => to(project.id))
            }}
          >
            New project
          </Button>
        </>
      }
    >
      {error && !data && <Problem error={error} again={again} />}
      {data?.length === 0 && <p className="muted">There is no project yet.</p>}
      {data && data.length > 0 && (
        <Rows label="Projects">
          {data.map(({ id, name }) => (
            <div key={id} role="listitem">
              <button type="button" className="menu-item" disabled={isHere(id)} onClick={() => move(id)}>
                <span className="grow cut">{name}</span>
                {isHere(id) && <span className="note">It is here</span>}
              </button>
            </div>
          ))}
          {outside && from.some(Boolean) && (
            <div role="listitem">
              <button type="button" className="menu-item" onClick={() => move(null)}>
                <span className="grow muted">{outside}</span>
              </button>
            </div>
          )}
        </Rows>
      )}
    </Dialog>
  )
}
