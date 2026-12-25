// From the tokens of marked to elements. No HTML is ever put into the page, so there is nothing to clean.
import type { Token, Tokens } from 'marked'
import { createContext, memo, use, useMemo, useState, type ReactNode } from 'react'
import { CodeBlock } from './code'
import { decode } from './decode'
import { languageOf } from './highlight'
import { Live } from './live'
import type { MathToken } from './math'
import { MathView } from './math-view'
import { Parser, type Block } from './parser'

/** A text in Markdown. With `live` it is still being written. */
export const Markdown = memo(function Markdown({ text, live = false }: { text: string; live?: boolean }) {
  const [parser] = useState(() => new Parser())
  const blocks = useMemo(() => parser.read(text, !live), [parser, text, live])
  const top = blocks.find(({ token }) => token.type === 'heading')?.token as Tokens.Heading | undefined
  return (
    <div className="prose">
      <Top value={top?.depth ?? 1}>
        {blocks.map((block, index) => (
          <BlockView key={block.key} block={block} live={live && index === blocks.length - 1} />
        ))}
      </Top>
    </div>
  )
})

/** The level of the first heading. The others go by it, because it does not change while a reply is written. */
const Top = createContext(1)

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
      return <CodeBlock key={key} text={token.text} language={languageOf(token.lang)} ended={isClosed(token.raw)} />
    case 'math':
      return <MathView key={key} block source={(token as MathToken).text} ended={/(\$\$|\\\])\s*$/.test(token.raw)} />
    case 'blockquote':
      return (
        <blockquote key={key} dir="auto">
          {drawBlocks(token.tokens, depth + 1)}
        </blockquote>
      )
    case 'list':
      return <List key={key} token={token as Tokens.List} depth={depth} />
    case 'table':
      return <Table key={key} token={token as Tokens.Table} />
    case 'hr':
      return <hr key={key} />
    case 'space':
      return null
    default: // HTML is shown as it was written
      return <p key={key}>{token.raw}</p>
  }
}

const drawBlocks = (tokens: Token[] | undefined, depth: number) => tokens?.map((token, index) => drawBlock(token, depth, index))

/** Whether the last line ends the code. A shorter fence belongs to code inside of the code. */
function isClosed(raw: string): boolean {
  const open = /^[ \t]*(`{3,}|~{3,})/.exec(raw)?.[1]
  const last = /\n[ \t>]*(`{3,}|~{3,})[ \t]*\n*$/.exec(raw)?.[1]
  return !!open && !!last && last.startsWith(open)
}

/** The page has its own title, and the message has one, so a reply begins at the third level. */
function Heading({ level, children }: { level: number; children: ReactNode }) {
  const Tag = `h${Math.min(6, 3 + Math.max(0, level - use(Top)))}` as 'h3'
  return <Tag className={`h${level}`}>{children}</Tag>
}

function Tick({ token: { checked } }: { token: Tokens.Checkbox }) {
  return <input type="checkbox" checked={checked} readOnly disabled aria-label={checked ? 'Done' : 'Open'} />
}

function List({ token, depth }: { token: Tokens.List; depth: number }) {
  const items = token.items.map((item, index) => (
    <li key={index} className={item.task ? 'task' : undefined}>
      {item.tokens.map((part, at) =>
        part.type === 'checkbox' ? <Tick key={at} token={part as Tokens.Checkbox} /> : drawBlock(part, depth + 1, at),
      )}
    </li>
  ))
  return token.ordered ? (
    <ol dir="auto" start={token.start === 1 ? undefined : Number(token.start)}>
      {items}
    </ol>
  ) : (
    <ul dir="auto">{items}</ul>
  )
}

function Table({ token: { header, rows, align } }: { token: Tokens.Table }) {
  const side = (index: number) => (align[index] ? { textAlign: align[index] } : undefined)
  return (
    // Wide tables scroll inside of their own box, with the keyboard too.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
    <div className="table" tabIndex={0}>
      <table dir="auto">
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
      case 'checkbox': // in a list with empty lines
        return <Tick key={key} token={token as Tokens.Checkbox} />
      case 'link':
        return (
          <Anchor key={key} href={decode(token.href)} text={token.text}>
            {drawInline(token.tokens, depth + 1)}
          </Anchor>
        )
      case 'image':
        return <Picture key={key} address={decode(token.href)} name={decode(token.text)} />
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
