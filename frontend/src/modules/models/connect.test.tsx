import { screen, within } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import type { Connection, Preset } from '../../api/types'
import { refusal } from '../../testing/server'
import { connection, withWindow } from '../../testing/window'

const window = withWindow()
const preset = (id: string, name: string, more: Partial<Preset> = {}) =>
  ({ id, name, protocol: 'openai-chat', base_url: `https://${id}.example/v1`, address_example: '', local: false, key: 'needed', key_url: '', key_prefixes: [], key_env: [], ...more }) as Preset
const PRESETS = [preset('anthropic', 'Anthropic', { key_prefixes: ['sk-ant-'] }), preset('mistral', 'Mistral'), preset('custom', 'Any', { base_url: '', key: 'optional' })]
let connections: Connection[]

beforeEach(() => {
  connections = []
  window.server
    .on('GET /presets', PRESETS)
    .on('GET /connections', () => connections)
    .on('PATCH /connections/{connection_id}', ({ body }) => (connections = [{ ...connections[0]!, ...body }])[0])
    .on('POST /connections', ({ body }) => {
      if (body.key === 'sk-ant-wrong' && !body.save_anyway) return refusal(422, 'bad_key', 'Anthropic did not accept the key.')
      connections = [connection({ preset: body.preset })]
      return connections[0]
    })
})

const key = () => screen.getByLabelText('API key')
const asked = () => window.server.to('POST /connections').map(({ body }) => body)
/** The first visit, with the form that is loaded for it. */
async function begin() {
  const user = await window.visit('/')
  await screen.findByLabelText('API key')
  return user
}

test('a pasted key says by itself where it belongs, and one can write as soon as it is connected', async () => {
  const user = await begin()
  await user.type(key(), 'sk-ant-good')
  await user.click(screen.getByRole('button', { name: 'Connect to Anthropic' }))
  expect(asked()).toEqual([{ preset: 'anthropic', key: 'sk-ant-good' }])
  expect(await screen.findByRole('textbox', { name: 'Message' })).toBeTruthy()
})

test('a key that was refused is only saved as long as it still stands there', async () => {
  const user = await begin()
  await user.type(key(), 'sk-ant-wrong{Enter}')
  expect(await screen.findByRole('button', { name: 'Save anyway' })).toBeTruthy()
  await user.type(key(), '-2')
  expect(screen.queryByText('Anthropic did not accept the key.')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Save anyway' })).toBeNull()
})

test('a refused key can be saved anyway', async () => {
  const user = await begin()
  await user.type(key(), 'sk-ant-wrong{Enter}')
  await user.click(await screen.findByRole('button', { name: 'Save anyway' }))
  expect(asked()[1]).toEqual({ preset: 'anthropic', key: 'sk-ant-wrong', save_anyway: true })
})

test('a key from a provider that is not in the list goes along to the form for any address', async () => {
  const user = await begin()
  await user.type(key(), 'my-key')
  await user.click(screen.getByRole('button', { name: 'any other address' }))
  await user.type(screen.getByLabelText('Address'), 'https://models.example/v1')
  await user.click(screen.getByRole('button', { name: 'Connect' }))
  expect(asked()).toEqual([{ preset: 'custom', base_url: 'https://models.example/v1', key: 'my-key', protocol: 'openai-chat' }])
})

test('a provider that is switched off is offered first, not only a new one', async () => {
  connections = [connection({ name: 'Work', enabled: false })]
  const user = await begin()
  const list = within(await screen.findByRole('list', { name: 'Connected already' }))
  expect(list.getByText('Off')).toBeTruthy()
  await user.click(list.getByRole('switch', { name: 'Use Work' }))
  expect(await screen.findByRole('textbox', { name: 'Message' })).toBeTruthy()
})

test('a server without a list of models leads to the page where one is added by name', async () => {
  connections = [connection({ name: 'Shed', models: [] })]
  const user = await begin()
  await user.click(await screen.findByRole('link', { name: 'Shed' }))
  await user.type(await screen.findByLabelText('Add a model by its name'), 'bean-1{Enter}')
  expect(window.server.to('PATCH /connections/{connection_id}')[0]!.body).toEqual({ options: { extra_models: ['bean-1'] } })
})

test('the shortcut for the list of models waits until there is a model', async () => {
  const user = await begin()
  await user.keyboard('{Control>}{Shift>}m{/Shift}{/Control}')
  await user.type(key(), 'sk-ant-good{Enter}')
  expect(await screen.findByRole('textbox', { name: 'Message' })).toBeTruthy()
  expect(screen.queryByRole('dialog', { name: 'Choose a model' })).toBeNull()
})

test('a key that is too short to show its end is still said to be there', async () => {
  connections = [connection({ name: 'Shed', key_hint: '' })]
  const user = await window.visit('/settings/models')
  expect(await screen.findByText('1 model · has a key')).toBeTruthy()
  await user.click(screen.getByRole('link', { name: 'Shed' }))
  expect(await screen.findByText('Saved')).toBeTruthy()
})

test('a server with headers can move to another address, with the headers entered again', async () => {
  connections = [connection({ name: 'Shed', preset: 'custom', header_names: ['X-Team'] })]
  const user = await window.visit('/settings/models/conn')
  await user.click((await screen.findAllByRole('button', { name: 'Change' }))[0]!)
  const address = screen.getByLabelText('Address')
  await user.clear(address)
  await user.type(address, 'https://new.example/v1')
  await user.type(screen.getByLabelText('API key'), 'k-1')
  await user.type(screen.getByLabelText('Headers'), 'blue')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(await screen.findByText('Write one header per line, with a colon after its name.')).toBeTruthy()
  await user.clear(screen.getByLabelText('Headers'))
  await user.type(screen.getByLabelText('Headers'), 'X-Team: blue')
  await user.click(screen.getByRole('button', { name: 'Save' }))
  expect(window.server.to('PATCH /connections/{connection_id}').map(({ body }) => body)).toEqual([
    { base_url: 'https://new.example/v1', key: 'k-1', headers: { 'X-Team': 'blue' }, save_anyway: false },
  ])
})

test('a server at an own address can go on without a key', async () => {
  connections = [connection({ name: 'Shed', preset: 'custom' })]
  const user = await window.visit('/settings/models/conn')
  await user.click(await screen.findByRole('button', { name: 'Remove the API key' }))
  expect(window.server.to('PATCH /connections/{connection_id}')[0]!.body).toEqual({ key: null, save_anyway: true })
})
