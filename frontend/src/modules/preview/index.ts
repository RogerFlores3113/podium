import './preview.css'
import { openPanel } from '../../core/layout'
import { lazily } from '../../core/lazily'
import type { Code, Module } from '../../core/module'
import { isLong, kindOf } from './written'

const open = ({ text, language }: Code) => openPanel('preview', { text, language })

export const previewModule: Module = {
  id: 'preview',
  name: 'Preview',
  about: 'Shows pages, drawings and documents that a model wrote beside the chat. Pages run there, but reach nothing outside.',
  fills: {
    codeAction: [
      { id: 'preview', name: 'Preview', icon: 'play', words: true, order: 10, when: code => !code.open && kindOf(code) !== 'code', run: open },
      { id: 'beside', name: 'Open beside the chat', icon: 'panel', order: 20, when: code => !code.open && kindOf(code) === 'code' && isLong(code), run: open },
    ],
    panel: [{ id: 'preview', view: lazily(() => import('./panel').then(module => module.PreviewPanel)) }],
  },
}
