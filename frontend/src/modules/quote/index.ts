import './quote.css'
import type { Module } from '../../core/module'
import { quote, QuoteButton, selected } from './button'

export const quoteModule: Module = {
  id: 'quote',
  name: 'Quotes',
  about: 'Select something in a chat or beside it to ask about exactly that.',
  fills: {
    overlay: [{ id: 'quote', view: QuoteButton }],
    command: [
      {
        id: 'quote',
        name: 'Quote the selected text',
        hidden: true,
        when: () => selected() !== null,
        run: () => quote(selected()!.text),
      },
    ],
  },
}
