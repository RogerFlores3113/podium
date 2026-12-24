import './projects.css'
import { dataOf } from '../../api/data'
import { onThisChat } from '../../chat/commands'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { navigate } from '../../core/router'
import { create, projectPath } from './actions'
import { MoveDialog, offerProjects, offerProjectsTo } from './move'
import { ProjectLink } from './link'
import { ProjectList } from './list'

export const projectsModule: Module = {
  id: 'projects',
  name: 'Projects',
  about: 'Chats that belong together, with instructions and files of their own.',
  fills: {
    page: [
      { path: '/projects', view: lazily(() => import('./all').then(module => module.AllProjects)) },
      { path: '/projects/:id', view: lazily(() => import('./page').then(module => module.ProjectPage)) },
    ],
    sidebarPart: [{ id: 'projects', order: 40, view: ProjectList }],
    chatHeader: [{ id: 'project', order: 5, view: ProjectLink }],
    chatAction: [{ id: 'move', name: 'Move to a project', many: true, order: 40, run: offerProjects }],
    fileAction: [{ id: 'move', name: 'Move to a project', run: offerProjectsTo }],
    overlay: [{ id: 'projects', view: MoveDialog }],
    command: [
      { id: 'newProject', name: 'New project', run: () => void create() },
      onThisChat('moveChat', 'Move this chat to a project', chat => offerProjects([chat])),
    ],
    finder: [
      {
        id: 'projects',
        name: 'Projects',
        order: 40,
        async find(text) {
          const projects = await dataOf('GET /projects')
          return projects
            .filter(({ name }) => name.toLowerCase().includes(text.toLowerCase()))
            .map(project => ({ id: project.id, name: project.name, run: () => navigate(projectPath(project.id)) }))
        },
      },
    ],
  },
}
