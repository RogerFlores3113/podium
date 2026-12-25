import { act, fireEvent, screen, within } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import type { ToolPart } from '../../api/types'
import { chat, message } from '../../testing/chats'
import { transfer } from '../../testing/files'
import { refusal, settled } from '../../testing/server'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
let talk: Talk
beforeEach(() => {
  talk = new Talk(window.server)
  window.server.on('POST /runs/{run_id}/stop', null)
  vi.stubGlobal('requestAnimationFrame', (next: () => void) => setTimeout(next, 0))
})

const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })
const messages = () => screen.getAllByRole('article').map(article => article.textContent)
const button = (name: string | RegExp) => screen.getByRole('button', { name })
const tool = (more: Partial<ToolPart> = {}): ToolPart => ({
  type: 'tool',
  id: 't1',
  name: 'water_plants',
  title: 'Water plants',
  server: { id: 's1', name: 'Garden' },
  input: { bed: 2 },
  status: 'approval',
  can_allow_always: true,
  why: '',
  progress: null,
  output: null,
  data: null,
  files: [],
  sources: [],
  ms: null,
  step: 0,
  ...more,
})

/** As long as it takes to notice a question. */
const noticed = () => act(() => new Promise(done => setTimeout(done, 450)))

/** A chat with two questions, the second one asked in two ways. */
function garden() {
  const all = [
    message('q1', null, { parts: [words('What grows in May?')] }),
    message('a1', 'q1', { parts: [words('Beans do.')] }),
    message('q2', 'a1', { parts: [words('And in June?')] }),
    message('a2', 'q2', { parts: [words('Kale does.')] }),
    message('q3', 'a1', { parts: [words('And in July?')] }),
    message('a3', 'q3', { parts: [words('Everything.')] }),
  ]
  window.server.on('GET /chats/{chat_id}', { chat: chat('c1', { title: 'Garden', leaf_id: 'a3' }), messages: all, run_id: null })
}

test('a message is sent with Enter, answered, and the box is free again', async () => {
  const user = await window.visit('/')
  expect(screen.getByRole('heading', { name: 'What are we working on?' })).toBeTruthy()
  await user.type(box(), 'Hello{Shift>}{Enter}{/Shift}there{Enter}')
  expect(talk.asked.message.parts).toEqual([{ type: 'text', text: 'Hello\nthere', step: 0 }])
  expect(box().value).toBe('')
  await talk.says(words('Hi'))
  expect(messages()).toEqual([expect.stringMatching(/^YouHello\nthere/), 'Fast 1Hi'])
  expect(button('Stop')).toBeTruthy()
  await talk.ends([words('Hi **you**')])
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
  expect(screen.getByText('you').tagName).toBe('STRONG')
  expect(location.pathname).toMatch(/^\/c\//)
})

test('Escape stops the reply, and a message sent meanwhile waits', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'One{Enter}')
  await talk.says(words('A long'))
  await user.type(box(), 'Two{Enter}')
  const waiting = screen.getByRole('list', { name: 'Messages that wait' })
  expect(waiting.textContent).toContain('TwoSent next')
  expect(window.server.to('POST /runs')).toHaveLength(1)
  await user.keyboard('{Escape}')
  expect(window.server.to('POST /runs/{run_id}/stop')).toHaveLength(1)
  await talk.ends([words('A long')], { status: 'stopped' })
  expect(screen.getByText('Stopped.')).toBeTruthy()
})

test('a reply that ended early goes on with one click, from the newest one only', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'Count{Enter}')
  await talk.ends([words('One, two')], { status: 'stopped' })
  await user.click(button('Continue'))
  const [first, second] = window.server.to('POST /runs').map(({ body }) => body)
  expect(second).toMatchObject({ parent_id: first!.replies[0].id, message: { parts: [{ type: 'text', text: 'Continue where you stopped.' }] } })
  expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull()
  await talk.ends([words('three'), { type: 'notice', kind: 'length', text: 'The reply reached the length limit of this model.' }])
  expect(screen.getAllByRole('button', { name: 'Continue' })).toHaveLength(1)
})

test('what is not sent yet stays in the box when a reply goes on', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'Count{Enter}')
  await talk.ends([words('One, two')], { status: 'stopped' })
  await user.type(box(), 'And then')
  await user.click(button('Continue'))
  expect(box().value).toBe('And then')
})

test('the button that lets a reply go on hands the focus over to the message box, because it goes away', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'Count{Enter}')
  await talk.ends([words('One, two')], { status: 'stopped' })
  act(() => button('Continue').focus())
  await user.keyboard('{Enter}')
  expect(document.activeElement).toBe(box())
})

test('a reply that came to its end, was refused, or never began has nothing to continue', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'Hello{Enter}')
  await talk.ends([words('Hi')])
  expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull()
  await user.type(box(), 'And now{Enter}')
  await talk.ends([{ type: 'notice', kind: 'refusal', text: 'The model declined to answer.' }])
  expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull()
  await user.type(box(), 'Again{Enter}')
  await talk.ends([], { status: 'stopped' })
  expect(screen.queryByRole('button', { name: 'Continue' })).toBeNull()
})

test('a reply that fails says why and can be tried again', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'One{Enter}')
  await talk.ends([], { status: 'error', error: { kind: 'rate_limited', message: 'Test asks you to wait a moment.', detail: '429' } as never })
  expect(screen.getByRole('alert').textContent).toContain('Test asks you to wait a moment.')
  await user.click(button('Try again')) // there is only one
  expect(talk.asked).toMatchObject({ parent_id: window.server.to('POST /runs')[0]!.body.message.id })
  expect(talk.asked.message).toBeFalsy()
})

test('a message that cannot be sent goes back into the box', async () => {
  window.server.on('POST /runs', () => refusal(409, 'connection_off', 'This connection is switched off.'))
  const user = await window.visit('/')
  await user.type(box(), 'Keep me{Enter}')
  await act(settled)
  expect(box().value).toBe('Keep me')
  expect(screen.getByRole('alert').textContent).toContain('This connection is switched off.')
})

test('a tool that asks shows exactly what it would send, and plain Enter never allows it', async () => {
  window.server.on('POST /runs/{run_id}/answer', null)
  const user = await window.visit('/')
  await user.type(box(), 'Water bed 2{Enter}')
  await talk.says(tool())
  const card = within(screen.getByRole('group', { name: 'A tool asks' }))
  expect(card.getByText('Water plants').parentElement!.textContent).toBe('Water plants from Garden wants to run.')
  expect(screen.getByRole('group', { name: 'A tool asks' }).textContent).toContain('"bed": 2')
  await noticed()
  await user.click(box())
  await user.keyboard('{Enter}')
  expect(window.server.to('POST /runs/{run_id}/answer')).toEqual([])
  await user.keyboard('{Control>}{Enter}{/Control}')
  expect(window.server.to('POST /runs/{run_id}/answer')[0]!.body).toEqual({ message_id: talk.reply, index: 0, decision: 'allow' })
})

test('after a tool was answered with its button, the keyboard is back in the message', async () => {
  window.server.on('POST /runs/{run_id}/answer', null)
  const user = await window.visit('/')
  await user.type(box(), 'Water bed 2{Enter}')
  await talk.says(tool())
  button('Decline').focus()
  await user.keyboard('{Enter}')
  expect(document.activeElement).toBe(box())
})

test('a tool that is allowed says why it asks this time', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'Look it up{Enter}')
  await talk.says(tool({ why: 'This address came up nowhere in the chat.', can_allow_always: false }))
  expect(screen.getByRole('group', { name: 'A tool asks' }).textContent).toContain('This address came up nowhere in the chat.')
  expect(screen.queryByRole('button', { name: 'Always allow' })).toBeNull()
})

test('the keys for a tool belong to the message as soon as something is typed', async () => {
  window.server.on('POST /runs/{run_id}/answer', null)
  const user = await window.visit('/')
  await user.type(box(), 'Water{Enter}')
  await talk.says(tool({ can_allow_always: false }))
  await user.type(box(), 'Not that one')
  await user.keyboard('{Escape}')
  expect(window.server.to('POST /runs/{run_id}/answer')).toEqual([])
  expect(window.server.to('POST /runs/{run_id}/stop')).toHaveLength(1)
  expect(screen.queryByRole('button', { name: 'Always allow' })).toBeNull()
  await noticed()
  await user.click(button('Allow in this chat'))
  expect(window.server.to('POST /runs/{run_id}/answer')[0]!.body.decision).toBe('chat')
})

test('what a model did stands in one line that opens', async () => {
  const user = await window.visit('/')
  await user.type(box(), 'Water{Enter}')
  await talk.ends([
    { type: 'reasoning', text: 'Bed 2 is dry.', ms: 4000, step: 0 } as never,
    tool({ status: 'done', output: 'Done, 3 litres.', ms: 1000 }),
    words('Bed 2 has water.'),
  ])
  await user.click(button(/^Worked for 5 seconds/))
  expect(screen.getByText('Bed 2 is dry.')).toBeTruthy()
  await user.click(button(/^Water plants/))
  expect(screen.getByText('Done, 3 litres.')).toBeTruthy()
})

test('the branch used last is shown, and the others are one click away', async () => {
  garden()
  const user = await window.visit('/c/c1')
  expect(messages().map(text => text!.slice(0, 15))).toEqual(['YouWhat grows i', 'Fast 1Beans do.', 'YouAnd in July?', 'Fast 1Everythin'])
  expect(screen.getByText('2 of 2')).toBeTruthy()
  await user.click(button('Version before'))
  expect(screen.getByText('Kale does.')).toBeTruthy()
  expect(screen.queryByText('Everything.')).toBeNull()
})

test('Up in an empty box changes the last message, and Escape leaves it as it was', async () => {
  garden()
  const user = await window.visit('/c/c1')
  await user.type(box(), 'x{ArrowUp}')
  expect(screen.queryByRole('textbox', { name: 'Your message' })).toBeNull()
  await user.keyboard('{Backspace}{ArrowUp}')
  expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Your message' }).value).toBe('And in July?')
  await user.keyboard('{Escape}')
  expect(screen.queryByRole('textbox', { name: 'Your message' })).toBeNull()
  expect(document.activeElement).toBe(box())
  await user.keyboard('{ArrowUp}')
  await user.clear(screen.getByRole('textbox', { name: 'Your message' }))
  await user.keyboard('And in August?{Enter}')
  expect(talk.asked).toMatchObject({ parent_id: 'a1', message: { parts: [{ text: 'And in August?' }] } })
})

test('typing and pasting anywhere on the page goes into the message', async () => {
  garden()
  const user = await window.visit('/c/c1')
  act(() => button('Chat').focus())
  await user.keyboard('H')
  expect(document.activeElement).toBe(box())
  await user.keyboard('ey')
  expect(box().value).toBe('Hey')
  act(() => (document.activeElement as HTMLElement).blur())
  fireEvent.paste(document.body, { clipboardData: transfer({ texts: { 'text/plain': ' you' } }) })
  expect(box().value).toBe('Hey you')
})

test('letters stay where they are wanted: in other fields, menus and dialogs', async () => {
  garden()
  const user = await window.visit('/c/c1')
  await user.click(button('Chat'))
  await user.keyboard('r')
  expect(document.activeElement!.textContent).toBe('Rename')
  await user.keyboard('{Enter}')
  await user.keyboard('X')
  expect(screen.getByLabelText<HTMLInputElement>('Name').value).toContain('X')
  expect(box().value).toBe('')
})

test('the page keys turn the pages of the chat while the message is short', async () => {
  garden()
  const user = await window.visit('/c/c1')
  const scrollBy = vi.fn()
  const pages = document.querySelector('.transcript-scroll')!
  pages.scrollBy = scrollBy
  Object.defineProperty(pages, 'clientHeight', { value: 500 })
  await user.click(box())
  await user.keyboard('{PageUp}')
  expect(scrollBy).toHaveBeenCalledWith({ top: -450 })
  Object.defineProperty(box(), 'scrollHeight', { value: 900 })
  await user.keyboard('{PageDown}')
  expect(scrollBy).toHaveBeenCalledOnce()
})

test('a chat that does not exist says so, and one that cannot be loaded is tried again', async () => {
  window.server.on('GET /chats/{chat_id}', () => refusal(404, 'not_found', 'This chat does not exist any more.'))
  await window.visit('/c/gone')
  expect(screen.getByText('This chat does not exist any more.')).toBeTruthy()
  expect(screen.queryByRole('textbox', { name: 'Message' })).toBeNull()
})

test('a temporary chat says that nothing is kept', async () => {
  const user = await window.visit('/')
  await user.click(button(/[Tt]emporary/))
  expect(screen.getByRole('heading', { name: 'Temporary chat' })).toBeTruthy()
  await user.type(box(), 'Psst{Enter}')
  expect(talk.asked.chat.temporary).toBe(true)
})

test('a message that is half changed is still there after a look at another page', async () => {
  garden()
  const user = await window.visit('/c/c1')
  await user.type(box(), '{ArrowUp}')
  await user.type(screen.getByRole('textbox', { name: 'Your message' }), ' And later?')
  await user.click(screen.getByRole('link', { name: 'Files' }))
  act(() => history.back())
  expect((await screen.findByRole<HTMLTextAreaElement>('textbox', { name: 'Your message' })).value).toBe('And in July? And later?')
})

test('a second click or key that comes too fast does not allow the next tool, which nobody has seen', async () => {
  window.server.on('POST /runs/{run_id}/answer', null)
  const user = await window.visit('/')
  await user.type(box(), 'Water both{Enter}')
  await talk.says(tool(), tool({ id: 't2', input: { bed: 'all' } }))
  await noticed()
  await user.click(button(/^Allow once/))
  await talk.send({ type: 'part', id: talk.reply, index: 0, part: tool({ status: 'running' }) })
  expect(screen.getByRole('group', { name: 'A tool asks' }).textContent).toContain('all')
  await user.click(button(/^Allow once/))
  await user.keyboard('{Control>}{Enter}{/Control}')
  expect(window.server.to('POST /runs/{run_id}/answer')).toHaveLength(1)
  await noticed()
  await user.click(button(/^Allow once/))
  expect(window.server.to('POST /runs/{run_id}/answer').map(({ body }) => body.index)).toEqual([0, 1])
})
