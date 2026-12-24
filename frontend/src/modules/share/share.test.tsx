import { screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import type { Sharing, TokenOut } from '../../api/schema'
import { someone } from '../../testing/people'
import { withWindow } from '../../testing/window'

const window = withWindow()
let sharing: Sharing
let tokens: TokenOut[]

beforeEach(() => {
  tokens = []
  sharing = {
    enabled: false,
    tools: [
      { name: 'search_chats', title: 'Search chats', about: 'Finds chats.', enabled: true },
      { name: 'ask_model', title: 'Ask a model', about: 'Costs money.', enabled: false },
    ],
    address: 'http://127.0.0.1:7635/mcp',
    program: { command: 'podium', args: ['mcp'], env: {} },
    placeholder: 'YOUR_TOKEN',
    apps: [
      {
        id: 'claude-code',
        name: 'Claude Code',
        ways: [
          { kind: 'program', how: 'Run this in a terminal.', text: 'claude mcp add podium -- podium mcp', format: 'shell' },
          { kind: 'address', how: 'Run this in a terminal.', text: 'claude mcp add podium http://127.0.0.1:7635/mcp --header "Authorization: Bearer YOUR_TOKEN"', format: 'shell' },
        ],
      },
      { id: 'other', name: 'Other apps', ways: [{ kind: 'program', how: 'Look for MCP.', text: '{"command": "podium"}', format: 'json' }] },
    ],
  }
  window.server
    .on('GET /mcp/share', () => sharing)
    .on('PATCH /mcp/share', ({ body }) => (sharing = { ...sharing, enabled: body.enabled ?? sharing.enabled, tools: sharing.tools.map(tool => ({ ...tool, enabled: body.tools?.includes(tool.name) ?? tool.enabled })) }))
    .on('GET /tokens', () => tokens)
    .on('POST /tokens', ({ body }) => {
      tokens = [{ id: 't1', name: body.name, hint: '…abcd', created_at: '2026-12-24T10:00:00Z', last_used_at: null }]
      return { ...tokens[0], token: 'pod_secret_abcd' }
    })
    .on('DELETE /tokens/{token_id}', () => ((tokens = []), null))
})

test('each app shows what to copy, the easier way first', async () => {
  const user = await window.visit('/settings/apps')
  await waitFor(() => expect(document.querySelector('.code')!.textContent).toContain('claude mcp add podium -- podium mcp')) // colours split it up
  await user.selectOptions(screen.getByRole('combobox', { name: 'App' }), 'Other apps')
  expect(screen.getByText('Look for MCP.')).toBeTruthy()
  expect(screen.queryByRole('radiogroup', { name: 'How' })).toBeNull()
})

test('a token goes into the text by itself, and the address is switched on with it', async () => {
  const user = await window.visit('/settings/apps')
  await user.click(await screen.findByRole('radio', { name: 'By address' }))
  expect(screen.getByText(/Bearer YOUR_TOKEN/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Create a token' }))
  expect(await screen.findByText(/Bearer pod_secret_abcd/)).toBeTruthy()
  expect(window.server.to('PATCH /mcp/share')[0]!.body).toEqual({ enabled: true })
  expect(window.server.to('POST /tokens')[0]!.body).toEqual({ name: 'Claude Code' })
  expect(within(screen.getByRole('list', { name: 'Tokens' })).getByText('Ends in …abcd · not used yet')).toBeTruthy()
})

test('what other apps can do is switched one by one', async () => {
  const user = await window.visit('/settings/apps')
  await user.click(await screen.findByRole('switch', { name: 'Ask a model' }))
  expect(window.server.to('PATCH /mcp/share')[0]!.body).toEqual({ tools: ['search_chats', 'ask_model'] })
  await user.click(screen.getByRole('switch', { name: 'Search chats' }))
  expect(window.server.to('PATCH /mcp/share')[1]!.body).toEqual({ tools: ['ask_model'] })
})

test('a token is removed only after a question', async () => {
  tokens = [{ id: 't1', name: 'Cursor', hint: '…abcd', created_at: '2026-12-24T10:00:00Z', last_used_at: '2026-12-24T10:00:00Z' }]
  const user = await window.visit('/settings/apps')
  await user.click(await screen.findByRole('button', { name: 'Remove' }))
  const question = within(screen.getByRole('dialog', { name: 'Remove the token for Cursor?' }))
  await user.click(question.getByRole('button', { name: 'Remove' }))
  expect(window.server.to('DELETE /tokens/{token_id}')).toHaveLength(1)
  expect(screen.queryByText('Cursor')).toBeNull()
})

test('guests do not see the page at all', async () => {
  await window.visit('/settings', { ...someone(), guest: true })
  expect(screen.queryByRole('link', { name: 'Other apps' })).toBeNull()
})
