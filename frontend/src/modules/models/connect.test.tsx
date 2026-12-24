import { fireEvent, screen, within } from '@testing-library/react'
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

test('a refusal that comes after the key was changed is told, but the old key cannot be saved any more', async () => {
  let answer: (refused: Response) => void = () => {}
  window.server.on('POST /connections', () => new Promise<Response>(resolve => (answer = resolve)))
  const user = await begin()
  await user.type(key(), 'sk-ant-old{Enter}')
  await user.type(key(), '-new')
  answer(refusal(422, 'bad_key', 'Anthropic did not accept the key.'))
  expect(await screen.findByText('Anthropic did not accept the key.')).toBeTruthy()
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
    { base_url: 'https://new.example/v1', key: 'k-1', headers: { 'X-Team': 'blue' } },
  ])
})

test('a server at an own address can go on without a key', async () => {
  connections = [connection({ name: 'Shed', preset: 'custom' })]
  const user = await window.visit('/settings/models/conn')
  await user.click(await screen.findByRole('button', { name: 'Remove the API key' }))
  expect(window.server.to('PATCH /connections/{connection_id}')[0]!.body).toEqual({ key: null, save_anyway: true })
})

const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name })

test('a server that runs on this computer is connected with one click', async () => {
  window.server.on('GET /connections/detect', [
    { preset: 'ollama', name: 'Ollama', base_url: 'http://localhost:11434', key_env: null, models: 3 },
    { preset: 'mistral', name: 'Mistral', base_url: 'https://mistral.example/v1', key_env: 'MISTRAL_KEY', models: null },
  ])
  const user = await begin()
  const found = within(await screen.findByRole('list', { name: 'Found on this computer' }))
  expect(found.getByText('Running on this computer · 3 models')).toBeTruthy()
  expect(found.getByText('Found a key in MISTRAL_KEY')).toBeTruthy()
  await user.click(found.getByRole('button', { name: 'Use Ollama' }))
  expect(await screen.findByText('Test is connected with 1 model.')).toBeTruthy()
  expect(asked()).toEqual([{ preset: 'ollama', base_url: 'http://localhost:11434' }])
})

test('a key that was found is read from its place, not copied', async () => {
  window.server.on('GET /connections/detect', [{ preset: 'mistral', name: 'Mistral', base_url: 'https://mistral.example/v1', key_env: 'MISTRAL_KEY', models: null }])
  const user = await begin()
  await user.click(await screen.findByRole('button', { name: 'Use Mistral' }))
  expect(asked()).toEqual([{ preset: 'mistral', base_url: 'https://mistral.example/v1', key_env: 'MISTRAL_KEY' }])
})

test('while the provider is asked, that is said and cannot be asked for twice', async () => {
  let answer: (made: Connection) => void = () => {}
  window.server.on('POST /connections', () => new Promise<Connection>(resolve => (answer = resolve)))
  const user = await begin()
  await user.type(key(), 'sk-ant-good{Enter}{Enter}')
  expect(screen.getByText('Asking for the list of models.')).toBeTruthy()
  expect(button('Connect to Anthropic').disabled).toBe(true)
  expect(asked()).toHaveLength(1)
  connections = [connection()]
  answer(connections[0]!)
  expect(await screen.findByRole('textbox', { name: 'Message' })).toBeTruthy()
})

test('a key that does not say whose it is waits until a provider is chosen', async () => {
  const user = await begin()
  await user.type(key(), 'my-key{Enter}')
  expect(button('Connect').disabled).toBe(true)
  expect(asked()).toEqual([])
  await user.selectOptions(screen.getByRole('combobox', { name: 'Which provider is it from?' }), 'Mistral')
  await user.click(button('Connect to Mistral'))
  expect(asked()).toEqual([{ preset: 'mistral', key: 'my-key' }])
})

test('a key that says whose it is goes there, whatever was chosen for another one', async () => {
  const user = await begin()
  await user.type(key(), 'my-key')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Which provider is it from?' }), 'Mistral')
  await user.clear(key())
  await user.type(key(), 'sk-ant-good')
  expect(screen.queryByRole('combobox', { name: 'Which provider is it from?' })).toBeNull()
  await user.click(button('Connect to Anthropic'))
  expect(asked()).toEqual([{ preset: 'anthropic', key: 'sk-ant-good' }])
})

test('before there is a key, the form says where to get one', async () => {
  window.server.on('GET /presets', [preset('anthropic', 'Anthropic', { key_url: 'https://a.example/keys' }), preset('mistral', 'Mistral', { key_url: 'https://m.example/keys' }), preset('shy', 'Shy')])
  const user = await begin()
  expect(screen.getByText(/^Get one from/).textContent).toBe('Get one from Anthropic or Mistral. Podium also works with any other address.')
  expect(screen.getByRole('link', { name: 'Mistral' }).getAttribute('href')).toBe('https://m.example/keys')
  await user.type(key(), 'my-key')
  expect(screen.queryByRole('link', { name: 'Mistral' })).toBeNull()
})

test('a known provider can be reached at another address, and still needs its key', async () => {
  const user = await begin()
  await user.click(button('any other address'))
  await user.selectOptions(screen.getByRole('combobox', { name: 'Provider' }), 'Mistral')
  const address = screen.getByLabelText<HTMLInputElement>('Address')
  expect(address.value).toBe('https://mistral.example/v1')
  expect(screen.queryByRole('combobox', { name: 'Protocol' })).toBeNull()
  await user.clear(address)
  await user.type(address, 'https://eu.example/v1')
  expect(button('Connect').disabled).toBe(true)
  await user.type(key(), 'my-key{Enter}')
  expect(asked()).toEqual([{ preset: 'mistral', base_url: 'https://eu.example/v1', key: 'my-key' }])
})

test('a server without a key only needs its address and how it is spoken to', async () => {
  const user = await begin()
  await user.click(button('any other address'))
  expect(button('Connect').disabled).toBe(true)
  await user.type(screen.getByLabelText('Address'), 'http://localhost:8000')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Protocol' }), 'Ollama')
  await user.click(button('Connect'))
  expect(asked()).toEqual([{ preset: 'custom', base_url: 'http://localhost:8000', protocol: 'ollama' }])
})

test('an address that is none cannot be saved anyway, and going back forgets it', async () => {
  window.server.on('POST /connections', () => refusal(422, 'invalid', 'This is not an address.'))
  const user = await begin()
  await user.click(button('any other address'))
  await user.type(screen.getByLabelText('Address'), 'shed{Enter}')
  expect(await screen.findByText('This is not an address.')).toBeTruthy()
  expect(screen.queryByRole('button', { name: 'Save anyway' })).toBeNull()
  await user.click(button('Back'))
  expect(screen.queryByText('This is not an address.')).toBeNull()
  expect(screen.getByPlaceholderText('Paste an API key')).toBeTruthy()
})

/** The dialog in the settings, with a key typed in and sent. */
async function add() {
  const user = await window.visit('/settings/models')
  await user.click(await screen.findByRole('button', { name: 'Add provider' }))
  const dialog = within(screen.getByRole('dialog', { name: 'Add provider' }))
  await user.type(dialog.getByLabelText('API key'), 'sk-ant-good')
  await user.click(await dialog.findByRole('button', { name: 'Connect to Anthropic' }))
}

test('a provider that is added in the settings stands in the list there', async () => {
  await add()
  expect(await within(await screen.findByRole('list', { name: 'Providers' })).findByRole('link', { name: 'Test' })).toBeTruthy()
  expect(screen.queryByRole('dialog', { name: 'Add provider' })).toBeNull()
  expect(location.pathname).toBe('/settings/models')
})

test('a provider that is added without any model opens the page where one is added by name', async () => {
  window.server.on('POST /connections', () => (connections = [connection({ models: [] })])[0])
  await add()
  expect(await screen.findByLabelText('Add a model by its name')).toBeTruthy()
  expect(screen.getByText('Test is connected.')).toBeTruthy()
  expect(location.pathname).toBe('/settings/models/conn')
})

test('a provider that is connected after its window was closed leads nowhere', async () => {
  let answer: (made: Connection) => void = () => {}
  window.server.on('POST /connections', () => new Promise<Connection>(resolve => (answer = resolve)))
  await add()
  fireEvent(screen.getByRole('dialog', { name: 'Add provider' }), new Event('cancel', { cancelable: true })) // what Esc does
  expect(screen.queryByRole('dialog', { name: 'Add provider' })).toBeNull()
  connections = [connection({ models: [] })]
  answer(connections[0]!)
  expect(await screen.findByText('Test is connected.')).toBeTruthy()
  expect(location.pathname).toBe('/settings/models')
})
