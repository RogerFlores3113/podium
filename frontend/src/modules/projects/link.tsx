import { useData } from '../../api/data'
import type { OpenChat } from '../../core/module'
import { Link } from '../../core/router'
import { useStore } from '../../core/store'
import { projectPath } from './actions'

/** In the bar over a chat: which project it belongs to. */
export function ProjectLink({ chat }: { chat: OpenChat }) {
  const id = useStore(chat.state, now => now.chat?.project_id ?? null)
  const { data } = useData('GET /projects', id ? {} : null)
  const project = data?.find(one => one.id === id)
  if (!project) return null
  return (
    <Link to={projectPath(project.id)} className="project-link cut">
      {project.name}
    </Link>
  )
}
