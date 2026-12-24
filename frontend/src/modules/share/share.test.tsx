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

test('a token can be made as well where it belongs in the words and not in the command', async () => {
  sharing.apps = [{ id: 'codex', name: 'Codex', ways: [{ kind: 'address', how: 'Set PODIUM_TOKEN to YOUR_TOKEN.', text: 'codex mcp add podium', format: 'shell' }] }]
  const user = await window.visit('/settings/apps')
  await user.click(await screen.findByRole('button', { name: 'Create a token' }))
  expect(await screen.findByText('Set PODIUM_TOKEN to pod_secret_abcd.')).toBeTruthy()
})

test('two switches one right after the other are both kept', async () => {
  const answers: (() => void)[] = []
  const now = () => ({ ...sharing })
  window.server.on('PATCH /mcp/share', async ({ body }) => {
    sharing = { ...sharing, tools: sharing.tools.map(tool => ({ ...tool, enabled: body.tools.includes(tool.name) })) }
    const saved = now()
    await new Promise<void>(answer => answers.push(answer))
    return saved
  })
  const user = await window.visit('/settings/apps')
  await user.click(await screen.findByRole('switch', { name: 'Ask a model' }))
  await user.click(screen.getByRole('switch', { name: 'Search chats' }))
  answers[0]!()
  await waitFor(() => expect(answers).toHaveLength(2))
  answers[1]!()
  expect(window.server.to('PATCH /mcp/share').map(({ body }) => body.tools)).toEqual([['search_chats', 'ask_model'], ['ask_model']])
  await waitFor(() => expect(screen.getByRole('switch', { name: 'Search chats' }).getAttribute('aria-checked')).toBe('false'))
  expect(screen.getByRole('switch', { name: 'Ask a model' }).getAttribute('aria-checked')).toBe('true')
})

test('what can be copied never holds a token that was removed, and says when nobody answers', async () => {
  const user = await window.visit('/settings/apps')
  await user.click(await screen.findByRole('radio', { name: 'By address' }))
  await user.click(screen.getByRole('button', { name: 'Create a token' }))
  await screen.findByText(/Bearer pod_secret_abcd/)
  await user.click(screen.getByRole('switch', { name: 'Answer at an address' }))
  expect(await screen.findByText('The token is in the text, but Podium does not answer at its address. Switch that on below.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Remove' }))
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }))
  expect(await screen.findByText(/Bearer YOUR_TOKEN/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Create a token' })).toBeTruthy()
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
