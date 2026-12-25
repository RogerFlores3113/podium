import { useMemo, useState } from 'react'
import { useData } from '../../api/data'
import type { Project } from '../../api/types'
import { chatItems } from '../../chat/menu'
import { useOnPage } from '../../chat/on-page'
import { addressOf, freshChat } from '../../chat/open'
import { ComposerView } from '../../chat/view/composer'
import { useMessageDrop } from '../../chat/view/intake'
import { ago } from '../../core/format'
import { useStaying } from '../../core/leaving'
import { useSlot } from '../../core/registry'
import { Link } from '../../core/router'
import { SidebarButton } from '../../shell/sidebar'
import { Button } from '../../ui/button'
import { KeptField } from '../../ui/fields'
import { Guard } from '../../ui/guard'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { changeProject, itemsFor } from './actions'

const MOST = 500 // chats, as many as the server gives at once

/** A project: a message box for a new chat in it, its chats, and what goes along with each of them. */
export function ProjectPage({ params }: { params: Record<string, string> }) {
  const { data, error, again } = useData('GET /projects')
  const project = data?.find(({ id }) => id === params.id)
  return (
    <>
      <header className="bar">
        <SidebarButton />
        <div className="grow" />
        {project && <MenuButton label="Project" align="end" items={() => itemsFor(project)} />}
      </header>
      {project ? (
        <Contents key={project.id} project={project} />
      ) : (
        <Page title="Project">
          {error && !data ? <Problem error={error} again={again} /> : data && <Nothing action={<Link to="/projects">All projects</Link>}>This project does not exist any more.</Nothing>}
        </Page>
      )}
    </>
  )
}

function Contents({ project }: { project: Project }) {
  const chat = useMemo(() => freshChat({ project_id: project.id, temporary: false }), [project.id])
  const [isAll, setAll] = useState(false)
  const { data: newest, error, again } = useData('GET /chats', { project_id: project.id })
  const all = useData('GET /chats', isAll ? { project_id: project.id, limit: MOST } : null)
  const data = all.data ?? newest
  const pinned = useStaying(data?.pinned) ?? []
  const others = useStaying(data?.chats) ?? []
  const parts = useSlot('projectPart')
  const drop = useMessageDrop(chat.composer)
  useOnPage(chat)
  return (
    <Page title={project.name}>
      <div className="project-box" {...drop.events}>
        <ComposerView chat={chat} />
        {drop.isOver && <div className="drop">Drop it here</div>}
      </div>
      <Section title="Instructions">
        <KeptField
          label="Instructions"
          hideLabel
          lines={3}
          placeholder="What every chat in this project should know, and how to answer in it."
          value={project.instructions}
          onSave={instructions => changeProject(project.id, { instructions })}
        />
      </Section>
      {parts.map(part => (
        <Guard key={part.id}>
          <part.view project={project} />
        </Guard>
      ))}
      <Section title="Chats">
        {error && !data && <Problem error={error} again={again} />}
        {data && !pinned.length && !others.length && <Nothing>No chats yet. Write a message above, or move a chat here from its menu.</Nothing>}
        {pinned.length + others.length > 0 && (
          <Rows label="Chats">
            {[...pinned, ...others].map(one => (
              <Row
                key={one.id}
                item
                title={
                  <Link to={addressOf(one.id)} className="row-link">
                    {one.title || 'New chat'}
                  </Link>
                }
                note={ago(one.updated_at)}
              >
                <MenuButton small align="end" label={`Menu of ${one.title || 'New chat'}`} items={() => chatItems([one])} />
              </Row>
            ))}
          </Rows>
        )}
        {all.error && !all.data && <Problem error={all.error} again={all.again} />}
        {!isAll && data?.more && (
          <Button className="more" onClick={() => setAll(true)}>
            Show older chats
          </Button>
        )}
        {all.data?.more && <p className="section-note">Only the newest {MOST} are listed here.</p>}
      </Section>
    </Page>
  )
}
