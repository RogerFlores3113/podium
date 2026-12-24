import { screen, within } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import { lastChoice } from '../../chat/models'
import { someone } from '../../testing/people'
import { Talk } from '../../testing/talk'
import { connection, model, withWindow } from '../../testing/window'

const window = withWindow()
const thinker = model('thinker', { name: 'Thinker', reasoning: { efforts: ['low', 'high'], default: 'high', can_turn_off: true } })
const ref = (connection_id: string, model_id: string) => ({ connection_id, model_id })

beforeEach(() => {
  lastChoice.set(null)
  window.server
    .on('GET /connections', [
      connection({ id: 'home', name: 'Home', models: [model('beans'), model('peas')] }),
      connection({ id: 'work', name: 'Work', models: [model('kale'), thinker, model('peas')] }),
    ])
    .on('POST /connections/{connection_id}/refresh', connection())
})

const button = () => screen.getByRole('button', { name: /^Model:/ })
const search = () => screen.getByRole('combobox', { name: 'Search models' })
const marked = () => screen.getAllByRole('option').find(option => option.getAttribute('aria-selected') === 'true')?.textContent

test('the list opens at the model that is used, so Enter changes nothing', async () => {
  const user = await window.visit('/', someone({ default_model: ref('work', 'kale') }))
  await user.click(button())
  expect(marked()).toBe('kale')
  await user.keyboard('{Enter}')
  expect(button().textContent).toBe('kale')
})

test('a search marks its best match, wherever the mark was before', async () => {
  const user = await window.visit('/', someone({ default_model: ref('home', 'peas') }))
  await user.click(button())
  await user.type(search(), 'ea')
  expect(marked()).toMatch(/^beans/)
})

test('the mark stays at its model when another one becomes the first favourite', async () => {
  const user = await window.visit('/', someone({ default_model: ref('home', 'peas') }))
  await user.click(button())
  await user.click(within(screen.getByRole('option', { name: /kale/ })).getByRole('button', { name: 'Add to favourites' }))
  expect(marked()).toMatch(/^peas/)
})

test('models with the same name are told apart by their connection, and the one that is picked is sent', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.click(button())
  await user.type(search(), 'peas')
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual(['peasHome', 'peasWork'])
  await user.keyboard('{ArrowDown}{Enter}')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{Enter}')
  expect(talk.asked.replies[0]!.model).toEqual(ref('work', 'peas'))
})

test('a favourite says where it is from when another connection has a model of that name', async () => {
  const user = await window.visit('/', someone({ ui: { favourites: ['work/peas', 'work/kale'] } }))
  await user.click(button())
  const liked = within(screen.getByRole('group', { name: 'Favourites' })).getAllByRole('option')
  expect(liked.map(option => option.textContent)).toEqual(['kale', 'peasWork'])
})

test('how long to think is shown on the button and sent, and the usual is left to the model', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/', someone({ default_model: ref('work', 'thinker') }))
  await user.click(button())
  expect(screen.getByRole<HTMLInputElement>('radio', { name: 'High' }).checked).toBe(true)
  await user.click(screen.getByRole('radio', { name: 'Off' }))
  await user.keyboard('{Escape}')
  expect(button().textContent).toBe('ThinkerOff')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{Enter}')
  expect(talk.asked.replies[0]).toMatchObject({ model: ref('work', 'thinker'), effort: 'none' })
})

test('hidden models are only found by a search, and favourites come first', async () => {
  const user = await window.visit('/', someone({ ui: { hidden_models: ['home/beans'], favourites: ['work/thinker'] }, default_model: ref('home', 'peas') }))
  await user.click(button())
  expect(within(screen.getByRole('group', { name: 'Favourites' })).getByRole('option').textContent).toContain('Thinker')
  expect(screen.queryByRole('option', { name: /beans/ })).toBeNull()
  await user.type(search(), 'beans')
  expect(screen.getByRole('option', { name: /beans/ })).toBeTruthy()
})

test('four models can answer at once, and a fifth takes the place of none of them', async () => {
  const user = await window.visit('/', someone({ default_model: ref('work', 'thinker') }))
  await user.click(button())
  await user.click(screen.getByRole('radio', { name: 'Low' }))
  await user.click(screen.getByRole('switch', { name: 'Ask several models at once' }))
  expect(screen.getByRole('option', { name: /Thinker/ }).textContent).toContain('Thinking: Low')
  for (const name of [/beans/, /kale/]) await user.click(screen.getByRole('option', { name }))
  const [atHome, atWork] = screen.getAllByRole('option', { name: /peas/ })
  await user.click(atHome!)
  await user.click(atWork!)
  expect(screen.getByText('4 models can answer at once. Take one away first.')).toBeTruthy()
  expect(screen.getAllByRole('option').filter(option => option.querySelector<HTMLElement>('.tick')!.style.visibility === 'visible')).toHaveLength(4)
  expect(screen.getByRole('option', { name: /Thinker/ }).querySelector<HTMLElement>('.tick')!.style.visibility).toBe('visible')
})

test('no model is asked for while a chat is still loading', async () => {
  window.server.on('GET /chats/{chat_id}', () => new Promise(() => {}))
  await window.visit('/c/11111111-1111-4111-8111-111111111111')
  expect(screen.getByRole('button', { name: 'Model' }).textContent).toBe('')
})
