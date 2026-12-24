import { screen } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import type { ToolPart } from '../../api/types'
import { someone } from '../../testing/people'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
beforeEach(() => {
  window.server
    .on('GET /mcp/servers', [])
    .on('GET /tools', [])
    .on('GET /search-engines', [])
    .on('GET /secrets', [])
})

const ran = (more: Partial<ToolPart> = {}): ToolPart => ({
  type: 'tool',
  id: 't',
  name: 'run_python',
  title: 'Running Python',
  server: null,
  input: { code: 'print(6 * 7)' },
  status: 'done',
  can_allow_always: true,
  why: '',
  progress: null,
  output: '42\n',
  data: null,
  files: [],
  sources: [],
  ms: 1200,
  step: 0,
  ...more,
})

test('a run opens to the code and what it printed', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Six by seven?{Enter}')
  await talk.ends([ran(), words('42.')])
  await user.click(screen.getByRole('button', { name: /^Ran Python/ }))
  expect(screen.getByText('What came back')).toBeTruthy()
  expect(document.querySelector('.tool')!.textContent).toContain('print(6 * 7)')
})

test('the files that left this computer for a run are named', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Add them up{Enter}')
  await talk.ends([ran({ data: { used: ['sales.csv', 'costs.csv'] } }), words('42.')])
  await user.click(screen.getByRole('button', { name: /^Ran Python/ }))
  expect(screen.getByText('Files it could use: sales.csv, costs.csv')).toBeTruthy()
})

test('a run that went wrong says so in its line and shows the error', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Divide{Enter}')
  await talk.ends([ran({ status: 'error', output: 'ZeroDivisionError: division by zero' }), words('No.')])
  await user.click(screen.getByRole('button', { name: /^Running Python.*did not work/ }))
  expect(screen.getByText('What went wrong')).toBeTruthy()
  expect(screen.getByText('ZeroDivisionError: division by zero')).toBeTruthy()
})

test('the key is asked for where the tools are, and gone with the module', async () => {
  await window.visit('/settings/tools')
  expect(await screen.findByRole('button', { name: 'Add: Key for E2B' })).toBeTruthy()
  await window.visit('/settings/tools', someone({ ui: { off: ['python'] } }))
  expect(screen.queryByRole('button', { name: 'Add: Key for E2B' })).toBeNull()
})
