import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, test, vi } from 'vitest'
import type { ToolPart } from '../../api/types'
import type { Step } from '../steps'
import { Elapsed, Plain, Steps, ToolDetail } from './steps'

afterEach(() => void vi.useRealTimers())

const tool = (more: Partial<ToolPart> = {}): ToolPart => ({
  type: 'tool',
  id: 't1',
  name: 'water_plants',
  title: 'Water plants',
  server: { id: 's1', name: 'Garden' },
  input: { bed: 2 },
  status: 'done',
  can_allow_always: true,
  why: '',
  progress: null,
  output: 'Done, 3 litres.',
  data: null,
  files: [],
  sources: [],
  ms: 1000,
  step: 0,
  ...more,
})
const search = (query: string): Step => ({ type: 'search', id: query, query, status: 'done', step: 0 }) as Step
const show = (steps: Step[], isLive = false) => render(<Steps steps={steps} isLive={isLive} since={Date.now()} />)
const text = () => document.body.textContent

test('a single tool opens straight to what it was sent and what came back, and closes again', async () => {
  show([tool()])
  const line = screen.getByRole('button', { name: /^Water plants/ })
  expect([line.getAttribute('aria-expanded'), text()]).toEqual(['false', 'Water plantsGarden'])
  await userEvent.click(line)
  expect(line.getAttribute('aria-expanded')).toBe('true')
  expect(text()).toContain('"bed": 2')
  expect(text()).toContain('What came backDone, 3 litres.')
  await userEvent.click(line)
  expect(text()).toBe('Water plantsGarden')
})

test('of several steps each opens for itself, and a search on the web has nothing to open', async () => {
  show([search('when to water beans'), tool({ id: 't1' }), tool({ id: 't2', title: 'Close the tap', output: 'Closed.' })])
  await userEvent.click(screen.getByRole('button', { name: /3 steps$/ }))
  expect(screen.getByText('when to water beans').closest('button')).toBeNull()
  await userEvent.click(screen.getByRole('button', { name: /^Close the tap/ }))
  expect(text()).toContain('Closed.')
  expect(text()).not.toContain('Done, 3 litres.')
})

test('a tool that failed says what went wrong, and that it did not work', async () => {
  show([tool({ status: 'error', output: 'The tap is stuck.' })])
  await userEvent.click(screen.getByRole('button', { name: /Garden · did not work$/ }))
  expect(text()).toContain('What went wrongThe tap is stuck.')
})

test('the progress of a tool is shown only while it runs', () => {
  const { rerender } = render(<ToolDetail part={tool({ status: 'running', output: null, progress: 'Bed 1 of 2' })} />)
  expect(screen.getByText('Bed 1 of 2')).toBeTruthy()
  rerender(<ToolDetail part={tool({ progress: 'Bed 1 of 2' })} />)
  expect(screen.queryByText('Bed 1 of 2')).toBeNull()
})

test('a tool that got nothing and gave nothing back shows no empty boxes', () => {
  render(<ToolDetail part={tool({ input: {}, output: ' \n' })} />)
  expect(text()).toBe('')
})

test('the pages that a tool found are links', () => {
  render(<ToolDetail part={tool({ sources: [{ url: 'https://www.beans.example/may', title: 'Beans in May' }] })} />)
  expect(screen.getByRole('link', { name: 'Beans in May' }).getAttribute('href')).toBe('https://www.beans.example/may')
})

test('files that a tool made are there without opening anything', () => {
  show([tool({ files: [{ type: 'file', file_id: 'f1', name: 'plan.pdf', mime: 'application/pdf', kind: 'pdf', size: 2000 }] })])
  expect(screen.getByRole('button', { name: /^plan\.pdf/ })).toBeTruthy()
})

test('a very long answer is cut until somebody wants all of it', async () => {
  render(<Plain text={`${'x'.repeat(4000)}the end`} />)
  expect(text()).not.toContain('the end')
  await userEvent.click(screen.getByRole('button', { name: 'Show all of it' }))
  expect(text()).toContain('the end')
  expect(screen.queryByRole('button')).toBeNull()
})

test('an answer that just fits is not cut', () => {
  render(<Plain text={'x'.repeat(4000)} />)
  expect(screen.queryByRole('button')).toBeNull()
})

const later = (seconds: number) => act(() => vi.advanceTimersByTime(seconds * 1000))

test('the time is shown once something takes longer than a moment', () => {
  vi.useFakeTimers()
  render(<Elapsed since={Date.now()} />)
  later(3)
  expect(text()).toBe('')
  later(2)
  expect(text()).toBe('5 seconds')
  later(60)
  expect(text()).toBe('1 min 5 s')
})

test('when nothing arrives for two minutes it says so, until something does', () => {
  vi.useFakeTimers()
  const since = Date.now()
  const { rerender } = render(<Elapsed since={since} beat="one" />)
  later(119)
  expect(text()).toBe('1 min 59 s')
  later(2)
  expect(text()).toBe('nothing new for 2 min 1 s')
  rerender(<Elapsed since={since} beat="two" />)
  later(1)
  expect(text()).toBe('2 min 2 s')
})
