import './diagrams.css'
import { lazily } from '../../core/lazily'
import type { Module } from '../../core/module'

export const diagramsModule: Module = {
  id: 'diagrams',
  name: 'Diagrams',
  about: 'Draws the diagrams that models write in Mermaid.',
  fills: { code: [{ languages: ['mermaid'], view: lazily(() => import('./view').then(module => module.Diagram)) }] },
}
