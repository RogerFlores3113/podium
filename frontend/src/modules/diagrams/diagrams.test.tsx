import { act, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { show } from '../../core/theme'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
const diagram = (code: string) => words(`\`\`\`mermaid\n${code}\n\`\`\``)
const GOOD = 'flowchart TD\n  A[Sow] --> B[Water]'
let drawn: Blob[]

beforeEach(() => {
  drawn = []
  vi.stubGlobal('URL', Object.assign(URL, { createObjectURL: (blob: Blob) => `blob:${drawn.push(blob)}`, revokeObjectURL: () => {} }))
})

async function ask() {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Draw it{Enter}')
  return { talk, user }
}

test('a diagram is drawn when its code is complete, and the code stays one click away', async () => {
  const { talk, user } = await ask()
  await talk.says(words('```mermaid\nflowchart TD\n  A[Sow] -->'))
  expect(screen.queryByRole('img', { name: 'Diagram' })).toBeNull()
  expect(document.querySelector('.code pre')!.textContent).toContain('A[Sow]')
  await talk.ends([diagram(GOOD)])
  const picture = await screen.findByRole<HTMLImageElement>('img', { name: 'Diagram' })
  expect([picture.src, picture.width > 50, picture.height > 50]).toEqual(['blob:1', true, true])
  expect(await drawn[0]!.text()).toContain('>Water</text>')
  await user.click(screen.getByRole('button', { name: 'Code' }))
  expect(screen.queryByRole('img', { name: 'Diagram' })).toBeNull()
  expect(document.querySelector('.code pre')!.textContent).toContain('A[Sow]')
  await user.click(screen.getByRole('button', { name: 'Diagram' }))
  expect(screen.getByRole('img', { name: 'Diagram' })).toBeTruthy()
})

test('a diagram with a mistake shows where it is, and its code', async () => {
  const { talk } = await ask()
  await talk.ends([diagram('flowchart TD\n  A[Sow] --> B{Water')])
  expect((await screen.findByText(/^This diagram cannot be drawn\./)).textContent).toBe(
    'This diagram cannot be drawn. Error at line 2, column 15: Unclosed node label: the `{` has no closing `}`. Add `}` to close it.',
  )
  expect(document.querySelector('.code pre')!.textContent).toContain('B{Water')
  expect(screen.queryByRole('button', { name: 'Code' })).toBeNull()
})

test('it can be looked at in a larger window', async () => {
  const { talk, user } = await ask()
  await talk.ends([diagram(GOOD)])
  await user.click(await screen.findByRole('button', { name: 'Show larger' }))
  const large = within(screen.getByRole('dialog', { name: 'Diagram' }))
  expect(large.getByRole('img', { name: 'Diagram' })).toBeTruthy()
  await user.click(large.getByRole('button', { name: 'Close' }))
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('other colours of the page draw it again', async () => {
  const { talk } = await ask()
  await talk.ends([diagram(`${GOOD}\n  B --> C[Pick]`)])
  await screen.findByRole('img', { name: 'Diagram' })
  act(() => show({ id: 'podium-dark', name: 'Dark', dark: true }))
  await waitFor(() => expect(screen.getByRole<HTMLImageElement>('img', { name: 'Diagram' }).src).toBe('blob:2'))
})
