import { act, screen, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { FilePart, ToolPart, UserSettings } from '../../api/types'
import { current } from '../../chat/open'
import { NARROW } from '../../core/layout'
import { MODEL } from '../../testing/chats'
import { fileFound, fileOut } from '../../testing/files'
import { someone } from '../../testing/people'
import { settled } from '../../testing/server'
import { Talk, words } from '../../testing/talk'
import { withWindow } from '../../testing/window'

const window = withWindow()
afterEach(() => void vi.unstubAllGlobals())
const fox: FilePart = { type: 'file', file_id: 'f1', name: 'red-fox.webp', mime: 'image/webp', kind: 'image', size: 200_000 }

const made = (more: Partial<ToolPart> = {}): ToolPart => ({
  type: 'tool',
  id: 't',
  name: 'create_image',
  title: 'Making a picture',
  server: null,
  input: { prompt: 'A red fox in the snow,\nseen from the side', name: 'red-fox' },
  status: 'done',
  can_allow_always: true,
  why: '',
  progress: null,
  output: 'Shown to the person and kept with this chat: red-fox.webp',
  data: null,
  files: [fox],
  sources: [],
  ms: 21_000,
  step: 0,
  ...more,
})

async function ask(part: ToolPart, settings: Partial<UserSettings> = {}) {
  const talk = new Talk(window.server)
  const user = await window.visit('/', someone(settings))
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Draw a fox{Enter}')
  await talk.ends([part, words('Here it is.')])
  return user
}
const detail = () => document.querySelector('.tool')!.textContent
const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' })

test('a picture stands under its line, and the line opens to what the model asked for', async () => {
  const user = await ask(made())
  expect(screen.getByRole('img', { name: 'red-fox.webp' })).toBeTruthy()
  await user.click(screen.getByRole('button', { name: /^Made a picture\s*red-fox/ }))
  expect(detail()).toBe('What the model asked forA red fox in the snow,\nseen from the side')
})

test('a changed picture says which ones it was made from', async () => {
  const user = await ask(made({ input: { prompt: 'Give it a hat', name: 'fox-with-hat', pictures: ['red-fox.webp', 'hat.png'] } }))
  await user.click(screen.getByRole('button', { name: /^Made a picture/ }))
  expect(detail()).toContain('Made fromred-fox.webp, hat.png')
})

test('a picture that was refused says why', async () => {
  const user = await ask(made({ status: 'error', files: [], output: 'OpenAI refused the request.' }))
  await user.click(screen.getByRole('button', { name: /^Making a picture.*did not work/ }))
  expect(detail()).toContain('What went wrongOpenAI refused the request.')
})

test('changing a picture begins a message with its name, because models know pictures by that', async () => {
  const user = await ask(made(), { image_model: MODEL })
  await user.click(screen.getByRole('button', { name: 'Change this picture' }))
  await user.keyboard('a blue hat')
  expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' }).value).toBe('Change red-fox.webp: a blue hat')
})

test('a picture of another chat comes along when it is to be changed, or no model would find it', async () => {
  const found = fileFound({ id: 'f9', name: 'blue-fox.png', kind: 'image', chat_id: 'c9' })
  window.server
    .on('GET /search', { chats: [], messages: [] })
    .on('GET /files/all', { files: [found], more: false })
    .on('GET /files/{file_id}', ({ path }) => (path.includes('f9') ? found : fileOut({ id: 'f1', name: 'red-fox.webp', kind: 'image', chat_id: current.get()!.id })))
    .on('POST /files/{file_id}/use', fileOut({ id: 'copy', name: 'blue-fox.png', kind: 'image' }))
  const user = await ask(made(), { image_model: MODEL })
  const change = async () => {
    await user.click(await within(await screen.findByRole('complementary')).findByRole('button', { name: 'Change this picture' }))
    await act(settled)
  }
  const pieces = () => screen.queryByRole('list', { name: 'Goes along with the message' })?.textContent
  await user.click(screen.getByRole('button', { name: 'red-fox.webp' }))
  await change()
  expect([box().value, pieces()]).toEqual(['Change red-fox.webp: ', undefined])
  await user.clear(box())
  await user.keyboard('{Control>}k{/Control}fox')
  await user.click(await screen.findByRole('option', { name: /blue-fox/ }))
  await screen.findByRole('complementary', { name: 'blue-fox.png' })
  await change()
  expect([box().value, pieces()]).toEqual(['Change blue-fox.png: ', 'blue-fox.png340 KB'])
  expect(window.server.to('POST /files/{file_id}/use').map(({ path, body }) => [path, body])).toEqual([['/api/files/f9/use', { chat_id: current.get()!.id }]])
})

test('in a narrow window the picture makes room for the message, which it would cover', async () => {
  const user = await ask(made(), { image_model: MODEL })
  window.server.on('GET /files/{file_id}', () => fileOut({ id: 'f1', name: 'red-fox.webp', kind: 'image', chat_id: current.get()!.id }))
  vi.stubGlobal('matchMedia', (media: string) => Object.assign(new EventTarget(), { matches: media === NARROW }))
  await user.click(screen.getByRole('button', { name: 'red-fox.webp' }))
  await user.click(await within(await screen.findByRole('complementary')).findByRole('button', { name: 'Change this picture' }))
  await act(settled)
  expect(screen.queryByRole('complementary')).toBeNull()
  expect([box().value, document.activeElement]).toEqual(['Change red-fox.webp: ', box()])
})

test('without a model for pictures nothing offers to change one', async () => {
  await ask(made())
  expect(screen.getByRole('button', { name: 'Download' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Change this picture' })).toBeNull()
})

test('the module can be switched off, and says what it is for', async () => {
  const user = await window.visit('/settings/modules', someone())
  const row = (await screen.findByText('Pictures')).closest('li') ?? document.body
  await user.click(within(row as HTMLElement).getByRole('switch', { name: /Pictures/ }))
  expect(window.server.to('PATCH /settings')[0]!.body.ui.off).toContain('pictures')
})
