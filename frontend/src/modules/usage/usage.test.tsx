import { act, screen, within } from '@testing-library/react'
import { expect, test } from 'vitest'
import type { ModelTotals } from '../../api/schema'
import { chat, message, MODEL } from '../../testing/chats'
import { settled } from '../../testing/server'
import { connection, model, withWindow } from '../../testing/window'
import { daysAgo } from './page'

const held = withWindow()

const totals = (more: Partial<ModelTotals> = {}): ModelTotals => ({
  connection_id: MODEL.connection_id,
  connection: 'Test',
  model_id: 'fast-1',
  model: 'Fast 1',
  replies: 12,
  input: 1_200_000,
  output: 80_000,
  cached: 0,
  cost: 1.236,
  unpriced: 0,
  ...more,
})
const rows = () => within(screen.getByRole('list', { name: 'Models' })).getAllByRole('listitem').map(row => row.textContent)

test('every model has a line with what it read, wrote and cost', async () => {
  held.server.on('GET /connections', [connection(), connection({ id: 'here', local: true })])
  held.server.on('GET /usage', [
    totals({ unpriced: 2 }),
    totals({ model_id: 'home', model: 'Home', connection_id: 'here', connection: 'Ollama', replies: 1, cost: 0, unpriced: 1 }),
    totals({ model_id: 'odd', model: 'Odd', replies: 3, cost: 0, unpriced: 3 }),
    totals({ model_id: 'free', model: 'Free', replies: 2, cost: 0 }),
  ])
  await held.visit('/settings/usage')
  expect(await screen.findByText(/^18 replies, about \$1\.24\./)).toBeTruthy()
  expect(rows()).toEqual([
    'Fast 1Test · 12 replies · 1.2M tokens read · 80k written · 2 without a known price$1.24',
    'HomeOllama · 1 reply · 1.2M tokens read · 80k writtenOn your computer',
    'OddTest · 3 replies · 1.2M tokens read · 80k writtenPrice not known',
    'FreeTest · 2 replies · 1.2M tokens read · 80k written$0.00',
  ])
})

test('it begins with the last 30 days, and can show today or all of it', async () => {
  held.server.on('GET /usage', [])
  const user = await held.visit('/settings/usage')
  expect(await screen.findByText('No model was asked in this time.')).toBeTruthy()
  await user.click(screen.getByRole('radio', { name: 'Today' }))
  await user.click(screen.getByRole('radio', { name: 'All time' }))
  await act(settled)
  expect(held.server.to('GET /usage').map(asked => asked.path)).toEqual([`/api/usage?since=${daysAgo(29)}`, `/api/usage?since=${daysAgo(0)}`, '/api/usage'])
})

test('days are counted by the calendar, over the end of a month and a year', () => {
  expect(daysAgo(0, new Date(2026, 2, 1, 0, 5))).toBe('2026-03-01')
  expect(daysAgo(1, new Date(2026, 2, 1, 23, 59))).toBe('2026-02-28')
  expect(daysAgo(29, new Date(2027, 0, 5))).toBe('2026-12-07')
})

const usage = (context: number) => ({ input: 0, output: 0, cached: 0, reasoning: 0, context, cost: null, ttft_ms: null, ms: null, tps: null })

test.each([
  [400, null],
  [620, '62% full'],
  [5000, '100% full'],
])('a chat of %i tokens with a model that reads 1000 says %s', async (context, words) => {
  held.server.on('GET /connections', [connection({ models: [model(MODEL.model_id, { name: 'Fast 1', context: 1000 })] })])
  const messages = [message('q', null), message('r', 'q', { usage: usage(context) }), message('q2', 'r')]
  held.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'q2' }), messages, run_id: null })
  await held.visit('/c/c1')
  await screen.findByText('Text of r')
  expect(screen.queryByText(/% full$/)?.textContent ?? null).toBe(words)
})

test('nothing is said about a model whose limit nobody knows', async () => {
  const messages = [message('q', null), message('r', 'q', { usage: usage(900_000) })]
  held.server.on('GET /chats/{chat_id}', { chat: chat('c1', { leaf_id: 'r' }), messages, run_id: null })
  await held.visit('/c/c1')
  await screen.findByText('Text of r')
  expect(screen.queryByText(/full$/)).toBeNull()
})
