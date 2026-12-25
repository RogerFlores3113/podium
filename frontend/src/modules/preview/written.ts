// What models have written that is worth looking at beside the chat.
import { Lexer, type Token } from 'marked'
import type { Message } from '../../api/types'
import type { Code } from '../../core/module'
import { languageOf } from '../../markdown/highlight'

export type Written = Pick<Code, 'text' | 'language'>
/** A page runs, a drawing is shown, a document is set. Code is only read. */
export type Kind = 'page' | 'drawing' | 'document' | 'code'

const LONG = 15 // lines
const KINDS = new Map<string, Kind>([['html', 'page'], ['htm', 'page'], ['xhtml', 'page'], ['svg', 'drawing'], ['md', 'document'], ['markdown', 'document']])

export function kindOf({ text, language }: Written): Kind {
  if (language === 'xml' && /^\s*(<\?xml[^>]*>\s*)?<svg[\s>]/.test(text)) return 'drawing'
  return KINDS.get(language) ?? 'code'
}

/** Code that fills the chat, so that it is better read beside it. */
export function isLong({ text }: Written): boolean {
  let lines = 1
  for (let at = text.indexOf('\n'); at !== -1; at = text.indexOf('\n', at + 1)) if (++lines > LONG) return true
  return false
}

const NAMES: Record<Kind, string> = { page: 'Page', drawing: 'Drawing', document: 'Document', code: 'Code' }
const ENDINGS: Record<Kind, string> = { page: 'html', drawing: 'svg', document: 'md', code: 'txt' }

/** What it calls itself, otherwise what it is. */
export function titleOf(written: Written): string {
  const kind = kindOf(written)
  const own =
    kind === 'document'
      ? /^#+[ \t]+(.+)$/m.exec(written.text)?.[1]
      : kind === 'code'
        ? written.language
        : new DOMParser().parseFromString(written.text, 'text/html').querySelector('title')?.textContent
  return own?.trim() || NAMES[kind]
}

/** A name for the file, made from the title. */
export function fileNameOf(written: Written): string {
  const kind = kindOf(written)
  const name = titleOf(written).replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '').slice(0, 60)
  const ending = kind === 'code' && /^[a-z0-9]{1,5}$/.test(written.language) ? written.language : ENDINGS[kind]
  return `${name || NAMES[kind]}.${ending}`
}

const known = new WeakMap<Message, readonly Written[]>()

/** What there is to look at in a message. Nothing while it is still being written. */
export function writtenIn(message: Message): readonly Written[] {
  if (message.status === 'running') return []
  const before = known.get(message)
  if (before) return before
  const found: Written[] = []
  for (const part of message.parts) if (part.type === 'text' && /```|~~~/.test(part.text)) collect(blocksOf(part.text), found)
  known.set(message, found)
  return found
}

function blocksOf(text: string): Token[] {
  try {
    return new Lexer().blockTokens(text.replace(/\r\n?/g, '\n'))
  } catch {
    return [] // thousands of nested quotes from a stuck model overflow the stack
  }
}

function collect(tokens: readonly Token[], found: Written[]): void {
  for (const token of tokens) {
    if (token.type === 'code') {
      const written = { text: token.text as string, language: languageOf(token.lang) }
      if (kindOf(written) !== 'code' || isLong(written)) found.push(written)
    } else if (token.type === 'list') for (const item of token.items) collect(item.tokens, found)
    else if ('tokens' in token && token.tokens && token.type === 'blockquote') collect(token.tokens, found)
  }
}
