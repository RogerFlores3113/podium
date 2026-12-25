import { useId } from 'react'
import type { Sheet } from './table'

const NUMBER = /^[-+]?[$€£]?\d[\d.,'\s]*[%$€£]?$/

/** Every sheet below the one before it. The first row says what the columns are, and stays while the others move. */
export function Tables({ sheets }: { sheets: Sheet[] }) {
  return sheets.map((sheet, index) => sheet.rows.length > 0 && <Table key={index} sheet={sheet} />)
}

function Table({ sheet: { name, rows } }: { sheet: Sheet }) {
  const id = useId()
  const [head, ...others] = rows
  const width = rows.reduce((most, row) => Math.max(most, row.length), 0)
  const isNumbers = Array.from({ length: width }, (_, column) => others.length > 0 && others.every(row => !row[column] || NUMBER.test(row[column])))
  const draw = (Cell: 'th' | 'td', row: string[]) => (
    <>
      {row.map((text, column) => (
        <Cell key={column} className={isNumbers[column] ? 'number' : ''}>
          {text}
        </Cell>
      ))}
      {row.length < width && <Cell colSpan={width - row.length} />}
    </>
  )
  return (
    <>
      {name && <h3 id={id}>{name}</h3>}
      <table aria-labelledby={name ? id : undefined} dir="auto">
        <thead>
          <tr>{draw('th', head!)}</tr>
        </thead>
        <tbody>
          {others.map((row, index) => (
            <tr key={index}>{draw('td', row)}</tr>
          ))}
        </tbody>
      </table>
    </>
  )
}
