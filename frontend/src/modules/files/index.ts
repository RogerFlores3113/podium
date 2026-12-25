import './files.css'
import { call } from '../../api/client'
import { current } from '../../chat/open'
import { told } from '../../chat/steps'
import { ago } from '../../core/format'
import { openPanel } from '../../core/layout'
import { lazily } from '../../core/lazily'
import type { Composer, Module } from '../../core/module'
import { pickFiles } from '../../ui/pick'
import { attach } from './attach'
import { placeOf } from './everywhere'
import { takeFiles, takeLongText } from './intake'
import { Passages } from './passages'
import { canSeeScreen, takeScreenshot } from './screen'
import { Earlier, lookingFor } from './window'

const add = async (composer: Composer) => {
  attach(await pickFiles({ multiple: true }), composer)
  composer.focus()
}

export const filesModule: Module = {
  id: 'files',
  name: 'Files',
  about: 'Pictures, PDFs, documents and code in messages, in projects, and in a library for every chat.',
  tools: ['search_files', 'read_file'],
  fills: {
    page: [{ path: '/files', view: lazily(() => import('./page').then(module => module.FilesPage)) }],
    sidebarRow: [{ id: 'files', name: 'Files', to: '/files', order: 30 }],
    projectPart: [{ id: 'files', order: 20, view: lazily(() => import('./list').then(module => module.ProjectFiles)) }],
    panel: [{ id: 'file', view: lazily(() => import('./viewer').then(module => module.FileViewer)) }],
    addMenu: [
      { id: 'files', name: 'Add photos and files', icon: 'file', order: 10, run: composer => void add(composer) },
      { id: 'earlierFile', name: 'Add an earlier file', icon: 'search', order: 11, run: lookingFor.set },
      { id: 'screenshot', name: 'Take a screenshot', icon: 'image', order: 12, when: canSeeScreen, run: composer => void takeScreenshot(composer) },
    ],
    command: [
      { id: 'addFiles', name: 'Add photos and files', when: () => current.get() !== null, run: () => void add(current.get()!.composer) },
      { id: 'addEarlierFile', name: 'Add an earlier file', when: () => current.get() !== null, run: () => lookingFor.set(current.get()!.composer) },
      { id: 'screenshot', name: 'Take a screenshot', when: () => current.get() !== null && canSeeScreen(), run: () => void takeScreenshot(current.get()!.composer) },
    ],
    overlay: [{ id: 'earlierFiles', view: Earlier }],
    intake: [
      { id: 'files', order: 10, take: takeFiles },
      { id: 'longText', order: 20, take: takeLongText },
    ],
    finder: [
      {
        id: 'files',
        name: 'Files',
        order: 50,
        async find(text) {
          const { files } = await call('GET /files/all', { text })
          return files.map(file => ({ id: file.id, name: file.name, note: `${ago(file.created_at)} · ${placeOf(file)}`, run: () => openPanel('file', file.id) }))
        },
      },
    ],
    toolView: [
      { tools: ['search_files'], line: part => told(part, 'Searching files', 'Searched files', part.input.query), view: Passages },
      { tools: ['read_file'], line: part => told(part, 'Reading a file', 'Read a file', part.data?.file_name ?? part.input.name) },
    ],
  },
}
