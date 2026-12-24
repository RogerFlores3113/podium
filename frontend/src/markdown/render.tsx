// From the tokens of marked to elements. No HTML is ever put into the page, so there is nothing to clean.
import type { Token, Tokens } from 'marked'
import { memo, useMemo, useState, type ReactNode } from 'react'
import { CodeBlock } from './code'
import { Live } from './live'
import type { MathToken } from './math'
import { MathView } from './math-view'
import { Parser, type Block } from './parser'

/** A text in Markdown. With `live` it is still being written. */
export const Markdown = memo(function Markdown({ text, live = false }: { text: string; live?: boolean }) {
  const [parser] = useState(() => new Parser())
  const blocks = useMemo(() => parser.read(text, !live), [parser, text, live])
  return (
    <div className="prose">
      {blocks.map((block, index) => (
        <BlockView key={block.key} block={block} live={live && index === blocks.length - 1} />
      ))}
    </div>
  )
})

const BlockView = memo(function BlockView({ block, live }: { block: Block; live: boolean }) {
  return <Live value={live}>{drawBlock(block.token)}</Live>
})

/** Deeper nesting is noise from a stuck model, and thousands of nested boxes can crash the tab. */
const DEEPEST = 24
const LONGEST_NOISE = 5000

function drawBlock(token: Token, depth = 0, key?: number): ReactNode {
  if (depth > DEEPEST) return <p key={key}>{token.raw.slice(0, LONGEST_NOISE)}</p>
  switch (token.type) {
    case 'heading':
      return <Heading key={key} level={token.depth}>{drawInline(token.tokens)}</Heading>
    case 'paragraph':
      return <p key={key}>{drawInline(token.tokens)}</p>
    case 'text': // in a list without empty lines
      return <span key={key}>{token.tokens ? drawInline(token.tokens) : decode(token.text)}</span>
    case 'code':
      return <CodeBlock key={key} text={token.text} language={languageOf(token.lang)} ended={/\n[ \t>]*(`{3,}|~{3,})[ \t]*\n*$/.test(token.raw)} />
    case 'math':
      return <MathView key={key} block source={(token as MathToken).text} ended={/(\$\$|\\\])\s*$/.test(token.raw)} />
    case 'blockquote':
      return <blockquote key={key}>{drawBlocks(token.tokens, depth + 1)}</blockquote>
    case 'list':
      return <List key={key} token={token as Tokens.List} depth={depth} />
    case 'table':
      return <Table key={key} token={token as Tokens.Table} />
    case 'hr':
      return <hr key={key} />
    case 'space':
    case 'def':
      return null
    default: // HTML is shown as it was written
      return <p key={key}>{token.raw}</p>
  }
}

const drawBlocks = (tokens: Token[] | undefined, depth: number) => tokens?.map((token, index) => drawBlock(token, depth, index))

/** The page has its own title, and the message has one, so a reply begins two levels further down. */
function Heading({ level, children }: { level: number; children: ReactNode }) {
  const Tag = `h${Math.min(6, level + 2)}` as 'h3'
  return <Tag className={`h${level}`}>{children}</Tag>
}

function List({ token, depth }: { token: Tokens.List; depth: number }) {
  const items = token.items.map((item, index) => (
    <li key={index} className={item.task ? 'task' : undefined}>
      {item.tokens.map((part, at) =>
        part.type === 'checkbox' ? (
          <input key={at} type="checkbox" checked={(part as Tokens.Checkbox).checked} readOnly disabled aria-label={item.checked ? 'Done' : 'Open'} />
        ) : (
          drawBlock(part, depth + 1, at)
        ),
      )}
    </li>
  ))
  return token.ordered ? <ol start={token.start === 1 ? undefined : Number(token.start)}>{items}</ol> : <ul>{items}</ul>
}

function Table({ token: { header, rows, align } }: { token: Tokens.Table }) {
  const side = (index: number) => (align[index] ? { textAlign: align[index] } : undefined)
  return (
    // Wide tables scroll inside of their own box, with the keyboard too.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="table" tabIndex={0}>
      <table>
        <thead>
          <tr>
            {header.map((cell, index) => (
              <th key={index} style={side(index)}>
                {drawInline(cell.tokens)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, at) => (
            <tr key={at}>
              {row.map((cell, index) => (
                <td key={index} style={side(index)}>
                  {drawInline(cell.tokens)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function drawInline(tokens: Token[] | undefined, depth = 0): ReactNode {
  if (depth > DEEPEST) return tokens?.map(token => token.raw).join('')
  return tokens?.map((token, key) => {
    switch (token.type) {
      case 'text':
        return token.tokens ? <span key={key}>{drawInline(token.tokens, depth + 1)}</span> : decode(token.text)
      case 'escape':
        return token.text
      case 'strong':
        return <strong key={key}>{drawInline(token.tokens, depth + 1)}</strong>
      case 'em':
        return <em key={key}>{drawInline(token.tokens, depth + 1)}</em>
      case 'del':
        return <del key={key}>{drawInline(token.tokens, depth + 1)}</del>
      case 'codespan':
        return <code key={key}>{token.text}</code>
      case 'inlineMath':
        return <MathView key={key} source={token.text} />
      case 'br':
        return <br key={key} />
      case 'link':
        return (
          <Anchor key={key} href={token.href} text={token.text}>
            {drawInline(token.tokens, depth + 1)}
          </Anchor>
        )
      case 'image':
        return <Picture key={key} address={token.href} name={token.text} />
      default: // HTML is shown as it was written, but many models use <br> in tables
        return /^<br\s*\/?>$/i.test(token.raw) ? <br key={key} /> : token.raw
    }
  })
}

const SAFE = /^(https?:|mailto:|tel:)/i

function Anchor({ href, text, children }: { href: string; text: string; children: ReactNode }) {
  if (!SAFE.test(href)) return <>{children}</>
  // The whole address is there on hover, because the words of a link can claim anything.
  const isNumber = /^\[?\d{1,3}\]?$/.test(text)
  return (
    <a href={href} data-tip={href.length > 120 ? `${href.slice(0, 120)}…` : href} className={isNumber ? 'cite' : undefined} target="_blank" rel="noreferrer">
      {children}
    </a>
  )
}

/**
 * Pictures from the web are not loaded by themselves: a text that a model has read somewhere could make it
 * write an address with parts of the chat in it, and loading the picture would send them there.
 */
function Picture({ address, name }: { address: string; name: string }) {
  if (/^data:image\//i.test(address)) return <img src={address} alt={name} />
  if (!SAFE.test(address)) return <>{name}</>
  return (
    <Anchor href={address} text="">
      {name || 'Picture'}
    </Anchor>
  )
}

const languageOf = (info: string | undefined) => (info ?? '').split(/[\s,{]/)[0]!.toLowerCase()

const ENTITIES: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0' }
let decoder: HTMLTextAreaElement | undefined

/** `&copy;` and the like. A text area turns them into letters without ever running anything. */
function decode(text: string): string {
  if (!text.includes('&')) return text
  return text.replace(/&(#x?[0-9a-f]+|[a-z][a-z0-9]*);/gi, (all, name: string) => {
    if (ENTITIES[name]) return ENTITIES[name]
    decoder ??= document.createElement('textarea')
    decoder.innerHTML = all
    return decoder.value
  })
}
