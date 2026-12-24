import './compare.css'
import type { Module } from '../../core/module'
import { columnsOf } from './columns'
import { Comparison } from './view'

export const compareModule: Module = {
  id: 'compare',
  name: 'Compare models',
  about: 'Asks up to four models the same question and shows their replies side by side. Choose them in the list of models.',
  fills: {
    turn: [{ id: 'compare', when: ({ chat, replies }) => columnsOf(chat.state.get().messages, replies).length > 1, view: Comparison }],
  },
}
