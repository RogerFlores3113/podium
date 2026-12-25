import { screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { NARROW } from '../../core/layout'
import { fireNews, frameIn } from '../../testing/frames'
import { someone } from '../../testing/people'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
afterEach(() => void vi.unstubAllGlobals())
const page = (name: string) => words(`Here it is:\n\n\`\`\`html\n<title>${name}</title><p>${name}</p>\n\`\`\``)
const panel = () => within(screen.getByRole('complementary', { name: /./ }))
const ask = async (user: Awaited<ReturnType<typeof window.visit>>, text: string) => user.type(screen.getByRole('textbox', { name: 'Message' }), `${text}{Enter}`)

async function withPage() {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await ask(user, 'A page, please')
  await talk.ends([page('First')])
  await user.click(await screen.findByRole('button', { name: 'Preview' }))
  await screen.findByTitle('First')
  return { talk, user }
}

test('a page opens beside the chat, and its code is one click away', async () => {
  const { user } = await withPage()
  expect(panel().getByRole('heading', { name: 'First' })).toBeTruthy()
  await user.click(panel().getByRole('radio', { name: 'Code' }))
  expect(screen.queryByTitle('First')).toBeNull()
  expect(document.querySelector('.panel pre')!.textContent).toContain('<p>First</p>')
})

test('a newer page takes the place of the one that is shown, and the older one can be gone back to', async () => {
  const { talk, user } = await withPage()
  await ask(user, 'Better')
  await talk.ends([page('Second')])
  expect(await screen.findByTitle('Second')).toBeTruthy()
  expect(panel().getByText('2 of 2 in this chat')).toBeTruthy()
  await user.click(panel().getByRole('button', { name: 'The one before' }))
  expect(await screen.findByTitle('First')).toBeTruthy()
  await ask(user, 'And another')
  await talk.ends([page('Third')])
  expect(screen.getByTitle('First')).toBeTruthy()
})

test('what a page may load from elsewhere is up to the person', async () => {
  const { user } = await withPage()
  fireNews(frameIn(document), { blocked: 'https://cdn.example/x.js' })
  fireNews(frameIn(document), { blocked: 'https://cdn.example/y.js' })
  fireNews(frameIn(document), { blocked: 'http://plain.example/z.js' })
  fireNews(frameIn(document), { blocked: 'inline' })
  fireNews(frameIn(document), { problem: 'Chart is not defined' })
  expect(screen.getByText('cdn.example')).toBeTruthy()
  expect(screen.queryByText(/Chart is not defined/)).toBeNull()
  await user.click(screen.getByRole('button', { name: 'Allow 1 site' }))
  expect(frameIn(document).getAttribute('src')).toBe('/preview?site=cdn.example')
  expect(screen.queryByText('cdn.example')).toBeNull()
})

test('a page cannot ask for more sites than the server allows', async () => {
  await withPage()
  for (let at = 0; at < 30; at++) fireNews(frameIn(document), { blocked: `https://cdn${at}.example/x.js` })
  expect(screen.getByRole('button', { name: 'Allow 20 sites' })).toBeTruthy()
})

test('an error on the page can be handed to the model', async () => {
  const { user } = await withPage()
  fireNews(frameIn(document), { problem: 'x is not defined' })
  fireNews(frameIn(document), { problem: 'and another' })
  await user.click(screen.getByRole('button', { name: 'Ask for a fix' }))
  expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' }).value).toBe('The page has an error: x is not defined\nPlease fix it.')
})

test('in a narrow window the page makes room for the message that asks for a fix', async () => {
  const { user } = await withPage()
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { matches: media === NARROW }))
  fireNews(frameIn(document), { problem: 'x is not defined' })
  await user.click(screen.getByRole('button', { name: 'Ask for a fix' }))
  expect(screen.queryByRole('complementary')).toBeNull()
  expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Message' }))
})

test('short code stays in the chat, long code can be opened beside it', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await ask(user, 'Code')
  await talk.ends([words(`\`\`\`python\nprint(1)\n\`\`\`\n\n\`\`\`python\n${'print(2)\n'.repeat(20)}\`\`\``)])
  const buttons = await screen.findAllByRole('button', { name: 'Open beside the chat' })
  expect(buttons).toHaveLength(1)
  await user.click(buttons[0]!)
  expect(await screen.findByRole('heading', { name: 'python' })).toBeTruthy()
})

test('the panel closes with the chat it belongs to', async () => {
  const { user } = await withPage()
  await user.click(screen.getByRole('link', { name: /^Settings/ }))
  await screen.findByRole('heading', { name: 'General' })
  expect(screen.queryByTitle('First')).toBeNull()
})

test('switched off, code has no preview', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/', someone({ ui: { off: ['preview'] } }))
  await ask(user, 'A page')
  await talk.ends([page('First')])
  expect(screen.queryByRole('button', { name: 'Preview' })).toBeNull()
})
