import { call, sentence } from '../../api/client'
import { changed, setData } from '../../api/data'
import type { ProjectChanges } from '../../api/schema'
import type { Chat, Project } from '../../api/types'
import { openChat } from '../../chat/open'
import { many } from '../../core/format'
import { navigate } from '../../core/router'
import { toast } from '../../core/toasts'
import { askFor, confirm } from '../../ui/dialog'

export const projectPath = (id: string): string => `/projects/${id}`

/** Asks for a name, and opens the new project unless something else is to happen with it. */
export async function create(then: (project: Project) => void = project => navigate(projectPath(project.id))): Promise<void> {
  const name = await askFor({ title: 'New project', label: 'Name', action: 'Create' })
  if (!name) return
  try {
    const project = await call('POST /projects', { body: { name } })
    setData('GET /projects', undefined, now => [project, ...now])
    changed('/projects')
    then(project)
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}

/** False when it did not work. The person has been told then. */
export async function changeProject(id: string, changes: ProjectChanges): Promise<boolean> {
  try {
    const saved = await call('PATCH /projects/{project_id}', { project_id: id, body: changes })
    setData('GET /projects', undefined, now => now.map(one => (one.id === id ? saved : one)))
    changed('/projects')
    return true
  } catch (error) {
    toast(sentence(error), { bad: true })
    return false
  }
}

export async function rename(project: Project): Promise<void> {
  const name = await askFor({ title: 'Rename project', label: 'Name', value: project.name, action: 'Save' })
  if (name && name !== project.name) await changeProject(project.id, { name })
}

export async function remove(project: Project): Promise<void> {
  const text = project.files
    ? `Its ${many(project.files, 'file')} will be deleted. Its chats stay in your list.`
    : 'Its chats stay in your list.'
  if (!(await confirm({ title: `Delete ${project.name}?`, text, action: 'Delete', danger: true }))) return
  try {
    await call('DELETE /projects/{project_id}', { project_id: project.id })
    if (location.pathname === projectPath(project.id)) navigate('/')
    changed('/projects', '/chats')
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}

/** Into a project, or with null out of the one they are in. False when that did not work. */
export async function moveChats(ids: string[], project_id: string | null): Promise<boolean> {
  try {
    await call('POST /chats/change', { body: { ids, project_id } })
    changed('/chats', '/projects')
    for (const id of ids) openChat(id)?.refresh()
    return true
  } catch (error) {
    toast(sentence(error), { bad: true })
    return false
  }
}

/** The mouse slips easily, and in the list of chats nothing shows where one went. */
export async function dropInto(project: Project, { id, project_id }: Pick<Chat, 'id' | 'project_id'>): Promise<void> {
  if (project.id === project_id || !(await moveChats([id], project.id))) return
  toast(`Moved to ${project.name}.`, { action: { name: 'Undo', run: () => void moveChats([id], project_id) } })
}

export async function moveFile(file_id: string, project_id: string | null): Promise<void> {
  try {
    await call('PATCH /files/{file_id}', { file_id, body: { project_id } })
    changed('/files', '/projects')
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}

export const itemsFor = (project: Project) => [
  { name: 'Rename', run: () => void rename(project) },
  { name: project.pinned_at ? 'Unpin' : 'Pin', run: () => void changeProject(project.id, { pinned: !project.pinned_at }) },
  'line' as const,
  { name: 'Delete', danger: true, run: () => void remove(project) },
]
