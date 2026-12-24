import './files.css'
import { dataOf } from '../../api/data'
import { current } from '../../chat/open'
import { told } from '../../chat/steps'
import { openPanel } from '../../core/layout'
import { lazily } from '../../core/lazily'
import type { Composer, Module } from '../../core/module'
import { pickFiles } from '../../ui/pick'
import { attach } from './attach'
import { takeFiles, takeLongText } from './intake'
import { about } from './kinds'
import { ProjectFiles } from './list'
import { Passages } from './passages'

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
    projectPart: [{ id: 'files', order: 20, view: ProjectFiles }],
    panel: [{ id: 'file', view: lazily(() => import('./viewer').then(module => module.FileViewer)) }],
    addMenu: [{ id: 'files', name: 'Add photos and files', icon: 'file', order: 10, run: composer => void add(composer) }],
    command: [{ id: 'addFiles', name: 'Add photos and files', when: () => current.get() !== null, run: () => void add(current.get()!.composer) }],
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
          const files = await dataOf('GET /files')
          return files
            .filter(({ name }) => name.toLowerCase().includes(text.toLowerCase()))
            .map(file => ({ id: file.id, name: file.name, note: about(file), run: () => openPanel('file', file.id) }))
        },
      },
    ],
    toolView: [
      { tools: ['search_files'], line: part => told(part, 'Searching files', 'Searched files', part.input.query), view: Passages },
      { tools: ['read_file'], line: part => told(part, 'Reading a file', 'Read a file', part.data?.file_name ?? part.input.name) },
    ],
  },
}
