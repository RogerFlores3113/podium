// The text of a CSV, TSV or Excel file as rows of cells.

export interface Sheet {
  /** Empty for a file that is one table. */
  name: string
  rows: string[][]
}

/** A workbook comes from the server as text: a line with "# " and its name before each sheet, tabs between the cells. */
export function sheetsOf(file: string, text: string): Sheet[] {
  if (!/\.xlsx$/i.test(file)) return [{ name: '', rows: rowsOf(text, separatorOf(text)) }]
  return text.split(/(?:^|\n\n)# /).slice(1).map(sheet => {
    const [name, ...lines] = sheet.split('\n')
    return { name: name!, rows: lines.filter(Boolean).map(line => line.split('\t')) }
  })
}

/** Where a comma stands in numbers, programs put a semicolon between the cells. */
function separatorOf(text: string): string {
  const first = text.replace(/"[^"]*"/g, '').split(/[\r\n]/, 1)[0]!
  const count = (sign: string) => first.split(sign).length
  return [',', ';', '\t', '|'].toSorted((a, b) => count(b) - count(a))[0]!
}

/** By RFC 4180: a cell in quotes can hold anything, and a quote in it is written twice. */
function rowsOf(text: string, separator: string): string[][] {
  const rows: string[][] = []
  const end = new RegExp(`${separator === '|' ? '\\|' : separator}|\\r?\\n|\\r|$`, 'g')
  let row: string[] = []
  let at = 0
  while (at < text.length || row.length) {
    let cell = ''
    if (text[at] === '"') {
      const close = endOfQuote(text, at + 1)
      cell = text.slice(at + 1, close).replaceAll('""', '"')
      at = Math.min(close + 1, text.length)
    }
    end.lastIndex = at
    const { 0: sign, index } = end.exec(text)!
    row.push(cell + text.slice(at, index))
    at = index + sign.length
    if (sign === separator) continue
    rows.push(row)
    row = []
  }
  return rows
}

function endOfQuote(text: string, from: number): number {
  let at = text.indexOf('"', from)
  while (at !== -1 && text[at + 1] === '"') at = text.indexOf('"', at + 2)
  return at === -1 ? text.length : at
}

/** The first whole rows of all sheets that have no more than `most` cells together. */
export function beginning(sheets: Sheet[], most: number): Sheet[] {
  let left = most
  return sheets.map(({ name, rows }) => ({ name, rows: rows.filter(row => (left -= row.length) >= 0) }))
}
