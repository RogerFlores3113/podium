import { useMemo } from 'react'
import { useData } from '../../api/data'
import type { Project } from '../../api/types'
import { chatItems } from '../../chat/menu'
import { useOnPage } from '../../chat/on-page'
import { addressOf, freshChat } from '../../chat/open'
import { ComposerView } from '../../chat/view/composer'
import { ago } from '../../core/format'
import { useStaying } from '../../core/leaving'
import { Link } from '../../core/router'
import { SidebarButton } from '../../shell/sidebar'
import { KeptField } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { changeProject, itemsFor } from './actions'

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
  const { data, error, again } = useData('GET /chats', { project_id: project.id })
  const pinned = useStaying(data?.pinned) ?? []
  const others = useStaying(data?.chats) ?? []
  useOnPage(chat)
  return (
    <Page title={project.name}>
      <div className="project-box">
        <ComposerView chat={chat} />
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
      </Section>
    </Page>
  )
}
