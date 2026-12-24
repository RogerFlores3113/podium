// Markdown that grows at its end. A block is over when the next one begins, so only the last block has
// to be read again when text arrives, and finished blocks are drawn once.
import { Lexer, type Links, type Token, type Tokens } from 'marked'
import { heal } from './heal'
import { options } from './math'

export interface Block {
  key: number
  token: Token
}

/** Longest run of text that is searched for emphasis and links in one go. For some patterns marked needs seconds beyond this. */
const MAX_INLINE = 6000
/** Longer runs are searched in pieces of about this size. */
const PIECE = 1500

export class Parser {
  #blocks: Block[] = []
  #text = ''
  #open = 0 // where the last block starts
  #finished = 0 // how many blocks are over
  #links: Links = {} // link definitions in finished blocks

  /** `done` reads the whole text once more without any healing, so what stays is exact. */
  read(text: string, done: boolean): Block[] {
    text = text.replace(/\r\n?/g, '\n') // before any place in it is counted
    if (done || !text.startsWith(this.#text)) this.#startOver()
    this.#text = text
    const rest = text.slice(this.#open)
    const lexer = new Lexer(options)
    // A copy: half a definition in the open block must not stick.
    const links: Links = { ...this.#links }
    lexer.tokens.links = links
    const tokens = lexSafely(lexer, done ? rest : heal(rest))
    const last = tokens.findLastIndex(token => token.type !== 'space')
    // Definitions at the end of the text can change links in any block.
    const mayKeep = !done || Object.keys(links).length === 0

    const next = this.#blocks.slice(0, this.#finished)
    let at = this.#open
    tokens.slice(0, last + 1).forEach((token, index) => {
      const isOpen = index === last
      if (isOpen) this.#open = at
      at += token.raw.length // exact for every block but the open one, the only one that was healed
      if (token.type === 'space') return
      if (token.type === 'def') {
        const { tag, href, title } = token as Tokens.Def
        if (!isOpen) this.#links[tag] ??= { href, title }
        if (/^([a-z][a-z\d+.-]*:|[/#.])/i.test(href)) return // "[Status]: done" leads nowhere, so it is text
      }
      const key = next.length
      const old = this.#blocks[key]
      const isSame = mayKeep && old?.token.raw === token.raw && old.token.type === token.type
      next.push(isSame ? old : { key, token })
      if (!isOpen) this.#finished = next.length
    })
    this.#blocks = next
    return next
  }

  /** The blocks stay until they are replaced, so what did not change keeps its identity. */
  #startOver(): void {
    this.#text = ''
    this.#links = {}
    this.#open = 0
    this.#finished = 0
  }
}

/** Every block of a finished text, with what is in it. */
export const lex = (text: string): Token[] => lexSafely(new Lexer(options), text.replace(/\r\n?/g, '\n'))

/** What `lexer.lex` does, but a huge run is read in pieces, and what cannot be read at all is one plain paragraph. */
function lexSafely(lexer: Lexer, source: string): Token[] {
  try {
    lexer.blockTokens(source, lexer.tokens)
    for (const { src, tokens } of lexer.inlineQueue) {
      lexer.state.inRawBlock = false
      for (const piece of inPieces(src)) lexer.inlineTokens(piece, tokens)
    }
    lexer.inlineQueue = []
    return lexer.tokens
  } catch {
    // Thousands of nested quotes from a stuck model overflow the stack.
    return [{ type: 'paragraph', raw: source, text: source, tokens: [plain(source)] } as Token]
  }
}

/** Cut where a line or a word ends. */
function inPieces(text: string): string[] {
  if (text.length <= MAX_INLINE) return [text]
  const pieces: string[] = []
  let from = 0
  while (from < text.length) {
    const end = from + PIECE
    const cut = end >= text.length ? text.length : Math.max(text.lastIndexOf('\n', end), text.lastIndexOf(' ', end)) + 1
    const to = cut > from ? cut : end
    pieces.push(text.slice(from, to))
    from = to
  }
  return pieces
}

const plain = (text: string): Token => ({ type: 'text', raw: text, text, escaped: false }) as Token
