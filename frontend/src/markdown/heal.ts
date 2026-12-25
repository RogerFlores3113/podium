// Makes a half-written end of Markdown look like what it is about to become, so text never flips under
// the reader. Two moves only: a marker that cannot be read yet is hidden, one that is open is closed.

/** `source` is the block that is still being written. */
export function heal(source: string): string {
  const fence = openFence(source)
  if (fence) return healCode(source, fence)
  // Maths runs to the end by itself. Only half of its closing mark has to go.
  if (inMath(source)) return source.replace(/\\$|(?<!\$)\$$/, '')

  source = source.replace(LONE_MARKER, '$1')
  const from = source.lastIndexOf('\n\n') + 1
  const before = source.slice(0, from)
  const last = source.slice(from)
  return before + (healTable(last) ?? closeInline(last))
}

// ---- blocks ----

/** A mark at the start of the last line with nothing after it yet: "-", "- [", "1.", "##", ">", "|", "``", "===". */
const LONE_MARKER =
  /(^|\n)[ \t]*(?:(?:[-*+]|\d{1,3}[.)])[ \t]+\[[ xX]?\]?|[-*+]|\d{1,3}[.)]?|#{1,6}|>|\||`{1,2}|~{1,2}|=+|-{2,}|\*{2,3}|_{1,3}|\${1,2})[ \t]*$/

interface Fence {
  start: number
  mark: string
}

/** The code block that has begun but not ended. */
function openFence(source: string): Fence | null {
  let open: Fence | null = null
  for (const line of source.matchAll(/^[ \t]*(?:(?:>|[-*+][ \t]|\d+[.)][ \t])[ \t]*)*(`{3,}|~{3,})([^\n]*)$/gm)) {
    const [all, mark, rest] = line as unknown as [string, string, string]
    if (!open) {
      const isInline = mark.startsWith('`') && rest.includes('`')
      if (!isInline) open = { start: line.index + all.indexOf(mark), mark }
    } else if (mark[0] === open.mark[0] && mark.length >= open.mark.length && rest.trim() === '') {
      open = null
    }
  }
  return open
}

function healCode(source: string, fence: Fence): string {
  const lastLine = source.lastIndexOf('\n')
  // "```py": the language may still grow, so it waits for the end of the line.
  if (lastLine < fence.start) return `${source.slice(0, fence.start)}${fence.mark}\n`
  const half = /^[ \t>]*(`+|~+)$/.exec(source.slice(lastLine + 1))?.[1]
  return half && fence.mark.startsWith(half) ? source.slice(0, lastLine) : source
}

/** True inside of a $$ or \[ block that has not ended. */
function inMath(source: string): boolean {
  let end = ''
  for (const line of source.split('\n')) {
    if (end) {
      if (line.includes(end)) end = ''
      continue
    }
    const open = /^ {0,3}(\$\$|\\\[)/.exec(line)
    if (!open) continue
    const wanted = open[1] === '$$' ? '$$' : '\\]'
    if (!line.slice(open[0].length).includes(wanted)) end = wanted
  }
  return end !== ''
}

/** A table whose second line has not arrived gets one, so it is a table from its first cell on. */
function healTable(source: string): string | null {
  const found = /(^|\n)(\|[^\n]*)(?:\n([|: -]*))?$/.exec(source)
  if (!found) return null
  const [, lead, head, rule] = found as unknown as [string, string, string, string | undefined]
  const above = source.slice(0, found.index)
  if (above.includes('|')) return null
  const cells = head.replace(/\\\|/g, '').split('|').slice(1)
  const columns = Math.max(1, cells.at(-1)!.trim() === '' ? cells.length - 1 : cells.length)
  const isComplete = rule && (rule.match(/-+/g)?.length ?? 0) >= columns && /\|\s*$/.test(rule)
  if (isComplete) return null
  return `${above}${lead}${closeInline(head)}\n${'| --- '.repeat(columns)}|`
}

// ---- inside a line ----

/** Closes `code`, **bold**, *em* and ~~strike~~, shows a half link as its text, hides a half picture, tag or entity. */
export function closeInline(text: string): string {
  const open: string[] = []
  // More than a few open marks is noise, not formatting.
  const finish = (rest: string) => (open.length && open.length <= 8 ? rest.trimEnd() + open.toReversed().join('') : rest)
  let link = -1
  let at = 0
  while (at < text.length) {
    const sign = text[at]!
    const rest = text.slice(0, at)
    if (sign === '\\') {
      if (at + 1 === text.length) return finish(rest)
      if (text[at + 1] === '(') {
        const end = text.indexOf('\\)', at + 2)
        if (end === -1 && mayBecomeMaths(text, at)) return finish(rest)
        if (end !== -1) at = end
      }
      at += 2
    } else if (sign === '$') {
      const next = afterDollar(text, at)
      if (next === null) return finish(rest)
      at = next
    } else if (sign === '`') {
      const length = runLength(text, at)
      const end = findRun(text, at + length, length)
      if (end === -1) {
        const hasContent = at + length < text.length
        return finish(hasContent ? text.replace(/`+$/, '') + '`'.repeat(length) : rest)
      }
      at = end + length
    } else if (sign === '*' || sign === '_' || sign === '~') {
      const length = runLength(text, at)
      const mark = sign.repeat(Math.min(length, 3))
      // At the very end it is an opening mark, or half a closing one.
      if (at + length === text.length && open.at(-1) !== mark) return finish(rest)
      if (sign !== '~' || length === 2) toggle(open, mark, text[at - 1] ?? ' ', text[at + length] ?? ' ')
      at += length
    } else if (sign === '[') {
      link = at
      at++
    } else if (sign === ']' && link !== -1) {
      const isPicture = text[link - 1] === '!'
      const shown = text.slice(0, isPicture ? link - 1 : link) + (isPicture ? '' : text.slice(link + 1, at))
      if (at + 1 === text.length) return finish(shown)
      if (text[at + 1] === '(') {
        at = closingBracket(text, at + 1)
        if (at === -1) return finish(shown)
      }
      link = -1
      at++
    } else {
      at++
    }
  }
  if (link !== -1 && !text.slice(link).includes('\n')) {
    text = text[link - 1] === '!' ? text.slice(0, link - 1) : text.slice(0, link) + text.slice(link + 1)
  }
  return finish(text.replace(/<[a-z/][^<>\s]*$|<br[ \t]*\/?$|&#?\w{0,8}$/i, ''))
}

/** Where to go on after a dollar sign, or null when half an expression has to be hidden. */
function afterDollar(text: string, at: number): number | null {
  const next = text[at + 1]
  if (next === undefined) return null
  if (next === '$') {
    const end = text.indexOf('$$', at + 2)
    if (end !== -1) return end + 2
    return mayBecomeMaths(text, at) ? null : at + 2
  }
  if (/[\s\d]/.test(next) || /\d/.test(text[at - 1] ?? '')) return at + 1 // money
  const rest = text.slice(at)
  const whole = /^\$(?:\\.|[^\\$\n])*?(?:\\.|[^\s\\$])\$(?![\dA-Z{])/.exec(rest)
  if (whole) return at + whole[0].length
  const isName = /^\$[a-z]{2}[a-z_]*[^\w$]/i.test(rest) // $HOME
  return !isName && !rest.includes('\n') && mayBecomeMaths(text, at) ? null : at + 1
}

/** Maths inside a line is short. After that the mark means something else, and what follows must not stay hidden. */
const mayBecomeMaths = (text: string, from: number) => text.length - from < 200

function toggle(open: string[], mark: string, before: string, after: string): void {
  if (open.at(-1) === mark && !/\s/.test(before)) {
    open.pop()
    return
  }
  const isInsideWord = /\w/.test(before) && (mark[0] === '_' || mark === '*')
  if (!/\s/.test(after) && !isInsideWord) open.push(mark)
}

function runLength(text: string, at: number): number {
  let length = 1
  while (text[at + length] === text[at]) length++
  return length
}

/** The next run of exactly this many backticks. */
function findRun(text: string, from: number, length: number): number {
  for (let at = from; at < text.length; at++) {
    if (text[at] !== '`') continue
    const found = runLength(text, at)
    if (found === length) return at
    at += found - 1
  }
  return -1
}

/** The bracket that closes the address of a link. */
function closingBracket(text: string, from: number): number {
  let depth = 0
  for (let at = from; at < text.length && text[at] !== '\n'; at++) {
    if (text[at] === '\\') at++
    else if (text[at] === '(') depth++
    else if (text[at] === ')' && --depth === 0) return at
  }
  return -1
}
