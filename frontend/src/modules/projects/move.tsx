import { useData } from '../../api/data'
import type { Chat } from '../../api/types'
import { many } from '../../core/format'
import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { Rows } from '../../ui/page'
import { create, moveChats } from './actions'

/** Chats that are looking for a project. */
export const moving = createOwn<Chat[] | null>(null)

export function MoveDialog() {
  const chats = useStore(moving)
  return chats && <Move chats={chats} onClose={() => moving.set(null)} />
}

function Move({ chats, onClose }: { chats: Chat[]; onClose(): void }) {
  const { data = [] } = useData('GET /projects')
  const now = new Set(chats.map(chat => chat.project_id))
  const move = (project_id: string | null) => {
    onClose()
    void moveChats(chats.map(({ id }) => id), project_id)
  }
  return (
    <Dialog
      title={chats.length === 1 ? 'Move to a project' : `Move ${many(chats.length, 'chat')} to a project`}
      onClose={onClose}
      actions={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            kind={data.length ? 'plain' : 'primary'}
            onClick={() => {
              onClose()
              void create(project => void moveChats(chats.map(({ id }) => id), project.id))
            }}
          >
            New project
          </Button>
        </>
      }
    >
      {data.length > 0 ? (
        <Rows label="Projects">
          {data.map(project => (
            <div key={project.id} role="listitem">
              <button type="button" className="menu-item" disabled={now.size === 1 && now.has(project.id)} onClick={() => move(project.id)}>
                <span className="grow cut">{project.name}</span>
                {now.size === 1 && now.has(project.id) && <span className="note">It is here</span>}
              </button>
            </div>
          ))}
          {[...now].some(Boolean) && (
            <div role="listitem">
              <button type="button" className="menu-item" onClick={() => move(null)}>
                <span className="grow muted">No project</span>
              </button>
            </div>
          )}
        </Rows>
      ) : (
        <p className="muted">There is no project yet.</p>
      )}
    </Dialog>
  )
}
