// What a text in Markdown says, without its signs: to be read aloud, or for one line in a message.
import type { Token, Tokens } from 'marked'
import { decode } from './decode'
import { lex } from './parser'

/** One entry for every paragraph, heading, line of a list and row of a table. Code and maths are left out. */
export function plainBlocks(markdown: string): string[] {
  return lex(markdown).flatMap(blocksOf).map(tidy).filter(Boolean)
}

function blocksOf(token: Token): string[] {
  switch (token.type) {
    case 'heading':
    case 'paragraph':
    case 'text':
      return [inline(token.tokens ?? [token])]
    case 'blockquote':
      return token.tokens!.flatMap(blocksOf)
    case 'list':
      return (token as Tokens.List).items.flatMap(item => item.tokens.flatMap(blocksOf))
    case 'table': {
      const { header, rows } = token as Tokens.Table
      return [header, ...rows].map(row => row.map(cell => inline(cell.tokens)).filter(Boolean).join(', '))
    }
    default:
      return []
  }
}

function inline(tokens: readonly Token[]): string {
  return tokens
    .map(token => {
      if (token.type === 'br' || /^<br\s*\/?>$/i.test(token.raw)) return ' '
      if (token.type === 'inlineMath' || token.type === 'html' || token.type === 'checkbox') return ''
      if (token.type === 'codespan') return token.text
      return 'tokens' in token && token.tokens ? inline(token.tokens) : decode('text' in token ? token.text : token.raw)
    })
    .join('')
}

const tidy = (text: string) => text.replace(/\s+/g, ' ').trim()
