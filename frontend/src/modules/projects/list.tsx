import { useData } from '../../api/data'
import type { Project } from '../../api/types'
import { CHAT, chatIn } from '../../chat/drag'
import { Link, usePath } from '../../core/router'
import { IconButton } from '../../ui/button'
import { useDrop } from '../../ui/drop'
import { MenuButton } from '../../ui/menu'
import { create, dropInto, itemsFor, projectPath } from './actions'

const SHOWN = 6

/** The projects in the sidebar, those used last first. */
export function ProjectList() {
  const { data = [] } = useData('GET /projects')
  const path = usePath()
  return (
    <section aria-label="Projects" className="projects">
      <div className="side-head-row">
        <h2 className="side-title">Projects</h2>
        <IconButton small icon="plus" label="New project" onClick={() => void create()} />
      </div>
      {data.slice(0, SHOWN).map(project => (
        <ProjectRow key={project.id} project={project} isOpen={path === projectPath(project.id)} />
      ))}
      {data.length > SHOWN && (
        <Link to="/projects" className="side-row quiet">
          <span className="cut">All projects</span>
        </Link>
      )}
    </section>
  )
}

/** A project, which takes chats that are dropped on it. */
function ProjectRow({ project, isOpen }: { project: Project; isOpen: boolean }) {
  const { isOver, events } = useDrop(data => void dropInto(project, chatIn(data)), CHAT)
  return (
    <div className="chat-row" {...events}>
      <Link to={projectPath(project.id)} className={isOver ? 'side-row takes' : 'side-row'} aria-current={isOpen ? 'page' : undefined}>
        <span className="cut">{project.name}</span>
      </Link>
      <MenuButton small label={`Menu of ${project.name}`} items={() => itemsFor(project)} />
    </div>
  )
}
