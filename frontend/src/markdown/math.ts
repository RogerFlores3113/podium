// Maths for marked: $$...$$ and \[...\] as blocks, $...$ and \(...\) inside a line.
import { Marked, type MarkedOptions, type TokenizerAndRendererExtension, type Tokens } from 'marked'

export interface MathToken extends Tokens.Generic {
  type: 'math' | 'inlineMath'
  text: string
}

const OPEN_BLOCK = /^ {0,3}(\$\$|\\\[)/
const REST_OF_LINE = /^[ \t]*(?:\n+|$)/

const blockMath: TokenizerAndRendererExtension = {
  name: 'math',
  level: 'block',
  start(source) {
    const found = /(?:^|\n) {0,3}(?:\$\$|\\\[)/.exec(source)
    return found ? found.index + (found[0].startsWith('\n') ? 1 : 0) : undefined
  },
  tokenizer(source): MathToken | undefined {
    const open = OPEN_BLOCK.exec(source)
    if (!open) return
    const from = open[0].length
    const to = source.indexOf(open[1] === '$$' ? '$$' : '\\]', from)
    // Without an end it runs to the end of the text, as an unfinished code block does.
    if (to === -1) return { type: 'math', raw: source, text: source.slice(from).trim() }
    const rest = REST_OF_LINE.exec(source.slice(to + 2))
    // "$$x$$ is the answer" belongs to the line.
    if (!rest) return
    return { type: 'math', raw: source.slice(0, to + 2) + rest[0], text: source.slice(from, to).trim() }
  },
}

// A single dollar opens maths only without a space after it, and closes only after a non-space and before
// nothing that begins a price or a name of a shell. So "$5 to $10" and "$HOME/$USER" stay text.
const IN_LINE = [
  /^\\\(([\s\S]+?)\\\)/,
  /^\$\$([^$]+?)\$\$/,
  /^\$(?![\s$])((?:\\.|[^\\$\n])*?(?:\\.|[^\s\\$]))\$(?![\dA-Z{])/,
]

const inlineMath: TokenizerAndRendererExtension = {
  name: 'inlineMath',
  level: 'inline',
  start(source) {
    const at = source.search(/\$|\\\(/)
    return at === -1 ? undefined : at
  },
  tokenizer(source, before): MathToken | undefined {
    if (/^\$(?!\$)/.test(source) && /\d$/.test(before.at(-1)?.raw ?? '')) return // "5$, 10$"
    for (const pattern of IN_LINE) {
      const found = pattern.exec(source)
      if (found) return { type: 'inlineMath', raw: found[0], text: found[1]!.trim() }
    }
    return
  },
}

const CJK = /[\u3000-\u303f\uff00-\uffef\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]/u

/**
 * Bold text next to Chinese, Japanese or Korean, where no spaces stand between words. The rules of Markdown
 * want one between a sign and a letter, so the stars of "**重点：**后面" would stay.
 */
const tightBold: TokenizerAndRendererExtension = {
  name: 'tightBold',
  level: 'inline',
  start(source) {
    const at = source.indexOf('**')
    return at === -1 ? undefined : at
  },
  tokenizer(source): Tokens.Strong | undefined {
    const [raw, text] = /^\*\*(?![\s*])((?:\\.|`[^`\n]*`|\*(?!\*)|[^*\\`\n])+)(?<!\s)\*\*(?!\*)/.exec(source) ?? []
    if (!raw || !text) return
    const isTight = /^[\p{P}\p{S}]|[\p{P}\p{S}]$/u.test(text) && CJK.test(text + (source[raw.length] ?? ''))
    return isTight ? { type: 'strong', raw, text, tokens: this.lexer.inlineTokens(text) } : undefined
  },
}

/** What the lexer of marked needs to know. */
export const options: MarkedOptions = new Marked({ gfm: true }).use({ extensions: [blockMath, inlineMath, tightBold] }).defaults
