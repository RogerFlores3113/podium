import { screen } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import type { EngineOut, SecretOut } from '../../api/schema'
import type { ToolPart } from '../../api/types'
import { MODEL } from '../../testing/chats'
import { someone } from '../../testing/people'
import { Talk, words } from '../../testing/talk'
import { connection, model, withWindow } from '../../testing/window'
import { aboutEngine } from './engine'

const window = withWindow()
const engine = (id: string, more: Partial<EngineOut> = {}): EngineOut => ({ id, name: id, description: `About ${id}.`, needs: 'nothing', ready: true, key_url: null, ...more })
const ENGINES = [engine('Tavily', { needs: 'key', ready: false, key_url: 'https://tavily.example/keys' }), engine('DuckDuckGo')]
let secrets: SecretOut[]

beforeEach(() => {
  secrets = []
  window.server
    .on('GET /mcp/servers', [])
    .on('GET /tools', [])
    .on('GET /search-engines', ENGINES)
    .on('GET /secrets', () => secrets)
})

const web = (name = 'Search the web') => screen.getByRole<HTMLButtonElement>('button', { name })

test('what the switch shows is what is sent, and the next chat begins the same way', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  expect(web().getAttribute('aria-pressed')).toBe('false')
  await user.click(web())
  expect(web().getAttribute('aria-pressed')).toBe('true')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'News?{Enter}')
  expect(talk.asked.options.web).toBe(true)
  await talk.ends([words('None.')])
  await user.click(screen.getByRole('button', { name: /^New chat/ }))
  expect(web().getAttribute('aria-pressed')).toBe('true')
})

test('with a model that cannot search, the switch is off and says so', async () => {
  window.server.on('GET /connections', [connection({ models: [model(MODEL.model_id, { tools: false })] })])
  await window.visit('/')
  const button = web('This model cannot search the web')
  expect([button.disabled, button.getAttribute('aria-pressed')]).toEqual([true, 'false'])
})

test('of several models one that can search is enough, because that one will', async () => {
  window.server.on('GET /connections', [connection({ models: [model(MODEL.model_id, { tools: false }), model('big-1', { name: 'Big 1' })] })])
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: /^Model:/ }))
  await user.click(screen.getByRole('switch', { name: 'Ask several models at once' }))
  await user.click(screen.getByRole('option', { name: /Big 1/ }))
  await user.keyboard('{Escape}')
  expect(screen.getByRole('button', { name: 'Model: 2 models' })).toBeTruthy()
  await user.click(web())
  expect(web().getAttribute('aria-pressed')).toBe('true')
})

test('a model without tools that searches by itself does not search with another engine', async () => {
  window.server.on('GET /connections', [connection({ models: [model(MODEL.model_id, { tools: false, web_search: true })] })])
  await window.visit('/', someone({ search_engine: 'Tavily' }))
  expect(web('This model cannot search the web').disabled).toBe(true)
})

test('while the chosen engine is not set up, the switch says that nothing is searched', async () => {
  await window.visit('/', someone({ search_engine: 'Tavily' }))
  const button = await screen.findByRole<HTMLButtonElement>('button', { name: 'Read web pages. Tavily is not set up, so nothing is searched.' })
  expect(button.disabled).toBe(false)
})

test('when only the provider may search and it does not for this model, the switch says so', async () => {
  await window.visit('/', someone({ search_engine: 'provider' }))
  expect(web('Read web pages. This model cannot search.').disabled).toBe(false)
})

test('a search shows the pages it found first, and what the model read when someone asks', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Beans?{Enter}')
  const part = { type: 'tool', id: 't', name: 'web_search', title: 'Searching the web', server: null, input: { query: 'when to sow beans' }, status: 'done', can_allow_always: false, why: '', progress: null, output: '1. Beans in May', data: null, files: [], sources: [{ url: 'https://beans.example/may', title: 'Beans in May' }], ms: 900, step: 0 } as ToolPart
  await talk.ends([part, words('In May.')])
  await user.click(screen.getByRole('button', { name: /^Searched the web/ }))
  expect(screen.getByRole('link', { name: 'Beans in May' }).getAttribute('href')).toBe('https://beans.example/may')
  expect(screen.queryByText('1. Beans in May')).toBeNull()
  await user.click(screen.getByRole('button', { name: 'What the model read' }))
  expect(screen.getByText('1. Beans in May')).toBeTruthy()
})

test('choosing an engine that needs a key offers to add one', async () => {
  window.server.on('PUT /secrets/{name}', () => {
    secrets = [{ name: 'Tavily', hint: '…9xyz', from: 'saved' }]
    return secrets[0]
  })
  const user = await window.visit('/settings/tools')
  await user.selectOptions(await screen.findByRole('combobox', { name: 'Search with' }), 'Tavily')
  expect(window.server.to('PATCH /settings')[0]!.body).toEqual({ search_engine: 'Tavily' })
  await user.click(await screen.findByRole('button', { name: 'Add: Key for Tavily' }))
  expect(screen.getByRole('link', { name: 'Get a key at Tavily' })).toBeTruthy()
  await user.type(screen.getByLabelText('API key'), 'tvly-9xyz{Enter}')
  expect(window.server.to('PUT /secrets/{name}')[0]).toMatchObject({ path: '/api/secrets/Tavily', body: { value: 'tvly-9xyz' } })
  expect(await screen.findByText('Ends in …9xyz')).toBeTruthy()
})

test('a key from the environment can be replaced, and only a saved one removed', async () => {
  secrets = [{ name: 'Tavily', hint: '…1234', from: 'environment' }]
  await window.visit('/settings/tools', someone({ search_engine: 'Tavily' }))
  expect(await screen.findByText('From the environment, ends in …1234')).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Change: Key for Tavily' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Remove: Key for Tavily' })).toBeNull()
})

test('a saved key that is too short to show its end is still said to be there', async () => {
  secrets = [{ name: 'Tavily', hint: '', from: 'saved' }]
  await window.visit('/settings/tools', someone({ search_engine: 'Tavily' }))
  expect(await screen.findByText('Saved')).toBeTruthy()
})

test('the choice says who gets to know what is searched for', () => {
  expect(aboutEngine('auto', ENGINES)).toBe("The model's provider where it searches well, otherwise DuckDuckGo.")
  expect(aboutEngine('Tavily', ENGINES)).toBe('About Tavily.')
  expect(aboutEngine('gone', ENGINES)).toBe('This engine does not exist any more.')
})
