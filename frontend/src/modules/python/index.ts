import { told } from '../../chat/steps'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'
import { PythonView } from './view'

export const pythonModule: Module = {
  id: 'python',
  name: 'Python',
  about: 'Lets models calculate, work with your files, draw charts and make new files with code. Needs a key for E2B, where the code runs.',
  tools: ['run_python'],
  fills: {
    settingsPart: [{ id: 'python', page: 'tools', order: 30, view: lazily(() => import('./settings').then(module => module.PythonSettings)) }],
    toolView: [{ tools: ['run_python'], line: part => told(part, 'Running Python', 'Ran Python'), view: PythonView }],
  },
}
