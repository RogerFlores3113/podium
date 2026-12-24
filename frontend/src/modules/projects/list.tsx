import { useData } from '../../api/data'
import { Link, usePath } from '../../core/router'
import { IconButton } from '../../ui/button'
import { MenuButton } from '../../ui/menu'
import { create, itemsFor, projectPath } from './actions'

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
        <div key={project.id} className="chat-row">
          <Link to={projectPath(project.id)} className="side-row" aria-current={path === projectPath(project.id) ? 'page' : undefined}>
            <span className="cut">{project.name}</span>
          </Link>
          <MenuButton small label={`Menu of ${project.name}`} items={() => itemsFor(project)} />
        </div>
      ))}
      {data.length > SHOWN && (
        <Link to="/projects" className="side-row quiet">
          <span className="cut">All projects</span>
        </Link>
      )}
    </section>
  )
}
