import { screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import type { Connection } from '../../api/types'
import { someone } from '../../testing/people'
import { refusal } from '../../testing/server'
import { connection, model, withWindow } from '../../testing/window'
import { aboutModel } from './connection'

const window = withWindow()
let connections: Connection[]

beforeEach(() => {
  connections = [connection()]
  window.server
    .on('GET /connections', () => connections)
    .on('PATCH /connections/{connection_id}', ({ body }) => (connections = [{ ...connections[0]!, ...body }])[0])
    .on('DELETE /connections/{connection_id}', () => {
      connections = []
      return null
    })
})

/** The page of the one connection there is. */
async function open(more: Partial<Connection> = {}, person = someone()) {
  connections = [connection(more)]
  const user = await window.visit('/settings/models/conn', person)
  await screen.findByRole('heading', { name: connections[0]!.name })
  return user
}
const sent = () => window.server.to('PATCH /connections/{connection_id}').map(({ body }) => body)
const kept = () => window.server.to('PATCH /settings').map(({ body }) => body)
const listed = () => within(screen.getByRole('list', { name: 'Models' })).queryAllByRole('listitem')
const lineOf = (name: RegExp) => within(listed().find(line => name.test(line.textContent!))!)

test('a new name is saved when its field is left, without the blanks around it', async () => {
  const user = await open()
  await user.clear(screen.getByLabelText('Name'))
  await user.type(screen.getByLabelText('Name'), ' Shed ')
  await user.tab()
  expect(await screen.findByRole('heading', { name: 'Shed' })).toBeTruthy()
  expect(sent()).toEqual([{ name: 'Shed' }])
})

test('a provider keeps its name when the field is left empty', async () => {
  const user = await open()
  await user.clear(screen.getByLabelText('Name'))
  await user.tab()
  expect(screen.getByRole('heading', { name: 'Test' })).toBeTruthy()
  expect(sent()).toEqual([])
  expect(screen.queryByText('Saved.')).toBeNull()
})

test('a name that could not be saved is taken back, and the reason is shown', async () => {
  const user = await open()
  window.server.on('PATCH /connections/{connection_id}', () => refusal(500, 'broken', 'The disk is full.'))
  await user.type(screen.getByLabelText('Name'), ' 2')
  await user.tab()
  expect(await screen.findByText('The disk is full.')).toBeTruthy()
  expect(await screen.findByRole('heading', { name: 'Test' })).toBeTruthy()
  expect(screen.queryByText('Saved.')).toBeNull()
})

test('a provider is shown as switched off before the server has answered', async () => {
  const user = await open()
  window.server.on('PATCH /connections/{connection_id}', () => new Promise(() => {}))
  await user.click(screen.getByRole('switch', { name: 'Use Test' }))
  expect(screen.getByRole('switch', { name: 'Use Test' }).getAttribute('aria-checked')).toBe('false')
  expect(sent()).toEqual([{ enabled: false }])
})

test('looking again shows the models that are new, and cannot be asked for twice at once', async () => {
  const user = await open()
  let answer: (now: Connection) => void = () => {}
  window.server.on('POST /connections/{connection_id}/refresh', () => new Promise<Connection>(resolve => (answer = resolve)))
  await user.click(screen.getByRole('button', { name: 'Look again' }))
  await user.click(screen.getByRole('button', { name: 'Look again' }))
  expect(window.server.to('POST /connections/{connection_id}/refresh')).toHaveLength(1)
  connections = [connection({ models: [model('fast-1', { name: 'Fast 1' }), model('fast-2')] })]
  answer(connections[0]!)
  expect(await screen.findByText('fast-2')).toBeTruthy()
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Look again' }).disabled).toBe(false)
})

test('what went wrong the last time stands on the page until another try works', async () => {
  const user = await open({ last_error: { kind: 'unreachable', message: 'The server does not answer.', detail: '' } })
  window.server.on('POST /connections/{connection_id}/refresh', () => (connections = [connection()])[0])
  await user.click(within(screen.getByRole('alert')).getByRole('button', { name: 'Try again' }))
  await waitFor(() => expect(screen.queryByText('The server does not answer.')).toBeNull())
  expect(listed()).toHaveLength(1)
})

test('when Podium itself cannot look again, it says so and keeps the list', async () => {
  const user = await open()
  window.server.on('POST /connections/{connection_id}/refresh', () => refusal(500, 'broken', 'That did not work.'))
  await user.click(screen.getByRole('button', { name: 'Look again' }))
  expect(await screen.findByText('That did not work.')).toBeTruthy()
  expect(listed()).toHaveLength(1)
})

test('a provider is removed only after a question, and then the list of all providers is shown', async () => {
  const user = await open()
  await user.click(screen.getByRole('button', { name: 'Remove Test' }))
  await user.click(within(screen.getByRole('dialog', { name: 'Remove Test?' })).getByRole('button', { name: 'Cancel' }))
  expect(window.server.to('DELETE /connections/{connection_id}')).toEqual([])
  await user.click(screen.getByRole('button', { name: 'Remove Test' }))
  await user.click(within(screen.getByRole('dialog', { name: 'Remove Test?' })).getByRole('button', { name: 'Remove' }))
  expect(await screen.findByText('No provider is connected yet.')).toBeTruthy()
  expect(location.pathname).toBe('/settings/models')
})

test('a provider that could not be removed is still there', async () => {
  const user = await open()
  window.server.on('DELETE /connections/{connection_id}', () => refusal(500, 'broken', 'That did not work.'))
  await user.click(screen.getByRole('button', { name: 'Remove Test' }))
  await user.click(within(screen.getByRole('dialog', { name: 'Remove Test?' })).getByRole('button', { name: 'Remove' }))
  expect(await screen.findByText('That did not work.')).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Test' })).toBeTruthy()
  expect(location.pathname).toBe('/settings/models/conn')
})

test('a model added by its name joins the others that were, and only blanks are no name', async () => {
  const user = await open({ options: { num_ctx: 8192, extra_models: ['bean-1'] } })
  const field = screen.getByLabelText<HTMLInputElement>('Add a model by its name')
  await user.type(field, '  {Enter}')
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Add' }).disabled).toBe(true)
  await user.type(field, 'bean-2 ')
  await user.click(screen.getByRole('button', { name: 'Add' }))
  expect(sent()).toEqual([{ options: { num_ctx: 8192, extra_models: ['bean-1', 'bean-2'] } }])
  await waitFor(() => expect(field.value).toBe(''))
})

test('the name of a model that could not be added stays in its field', async () => {
  const user = await open()
  window.server.on('PATCH /connections/{connection_id}', () => refusal(500, 'broken', 'The disk is full.'))
  await user.type(screen.getByLabelText('Add a model by its name'), 'bean-2{Enter}')
  expect(await screen.findByText('The disk is full.')).toBeTruthy()
  expect(screen.getByLabelText<HTMLInputElement>('Add a model by its name').value).toBe('bean-2')
})

test('only a model that was added by hand can be taken out again', async () => {
  const user = await open({ models: [model('bean-1'), model('fast-1')], options: { extra_models: ['bean-1'] } })
  expect(lineOf(/fast-1/).queryByRole('button', { name: 'Remove' })).toBeNull()
  await user.click(lineOf(/bean-1/).getByRole('button', { name: 'Remove' }))
  expect(sent()).toEqual([{ options: { extra_models: [] } }])
})

test('a hidden model stays on this page, where it can be shown again', async () => {
  const user = await open({}, someone({ ui: { hidden_models: ['work/kale'] } }))
  await user.click(lineOf(/Fast 1/).getByRole('button', { name: 'Hide from the list of models' }))
  await user.click(lineOf(/Fast 1/).getByRole('button', { name: 'Show in the list of models' }))
  expect(lineOf(/Fast 1/).getByRole('button', { name: 'Hide from the list of models' })).toBeTruthy()
  await waitFor(() => expect(kept()).toEqual([{ ui: { hidden_models: ['work/kale', 'conn/fast-1'] } }, { ui: { hidden_models: ['work/kale'] } }]))
})

test('a star makes a model a favourite, and a second click takes it back', async () => {
  const user = await open()
  const star = () => lineOf(/Fast 1/).getByRole('button', { name: 'Favourite' })
  await user.click(star())
  expect(star().getAttribute('aria-pressed')).toBe('true')
  await user.click(star())
  expect(star().getAttribute('aria-pressed')).toBe('false')
  await waitFor(() => expect(kept()).toEqual([{ ui: { favourites: ['conn/fast-1'] } }, { ui: { favourites: [] } }]))
})

test('of very many models the first are listed, and a search reaches all of them', async () => {
  const user = await open({ models: Array.from({ length: 75 }, (_, index) => model(`maker/bean-${index}`)) })
  expect(listed()).toHaveLength(60)
  expect(screen.getByText('15 more. Search to find them.')).toBeTruthy()
  expect(screen.queryByText('maker/bean-74')).toBeNull()
  await user.type(screen.getByLabelText('Search models'), 'bean-74')
  expect(screen.getByText('maker/bean-74')).toBeTruthy()
  expect(screen.queryByText('maker/bean-1')).toBeNull()
  await user.type(screen.getByLabelText('Search models'), 'qqq')
  expect(listed()).toEqual([])
  expect(screen.getByText('No model is called that.')).toBeTruthy()
})

test('a search can be taken back when the list has become short meanwhile', async () => {
  const user = await open({ models: Array.from({ length: 14 }, (_, index) => model(`bean-${index}`)) })
  await user.type(screen.getByLabelText('Search models'), 'bean')
  window.server.on('POST /connections/{connection_id}/refresh', () => (connections = [connection({ models: [model('kale')] })])[0])
  await user.click(screen.getByRole('button', { name: 'Look again' }))
  expect(await screen.findByText('No model is called that.')).toBeTruthy()
  await user.clear(screen.getByLabelText('Search models'))
  expect(lineOf(/kale/)).toBeTruthy()
  expect(screen.queryByLabelText('Search models')).toBeNull()
})

test('a server that names no model one can talk to says what to do', async () => {
  await open({ models: [model('vectors', { kind: 'embedding' })] })
  expect(listed()).toEqual([])
  expect(screen.getByText(/Check the address, or add a model by its name\./)).toBeTruthy()
})

test('the line about a model has what is known, and stays empty when nothing is', () => {
  const known = { context: 200_000, images: true, reasoning: { efforts: [], can_turn_off: false }, price: { input: 3, output: 15 }, ends: '2027-01-31' }
  expect(aboutModel(model('fast-1', { name: 'Fast 1', ...known }))).toBe('fast-1 · 200k context · sees pictures · thinks · $3 in, $15 out per million tokens · ends 2027-01-31')
  expect(aboutModel(model('bean', { name: 'bean', size: 4_700_000_000, loaded: true, price: { input: 0, output: 0 } }))).toBe('4.7 GB · loaded · free')
  expect(aboutModel(model('bean'))).toBe('')
})

test('an own server can speak another protocol, a known provider cannot', async () => {
  const user = await open({ preset: 'custom' })
  await user.selectOptions(screen.getByRole('combobox', { name: 'Protocol' }), 'Anthropic Messages')
  expect(sent()).toEqual([{ protocol: 'anthropic', save_anyway: true }])
  await waitFor(() => expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Protocol' }).value).toBe('anthropic'))
})

test('a known provider has no lines for a protocol, for headers, or for going on without a key', async () => {
  await open()
  expect(screen.getByText('Ends in …1234')).toBeTruthy()
  expect(screen.queryByRole('combobox', { name: 'Protocol' })).toBeNull()
  expect(screen.queryByText('Headers')).toBeNull()
  expect(screen.queryByRole('button', { name: 'Remove the API key' })).toBeNull()
})

test('a protocol that could not be saved is taken back', async () => {
  const user = await open({ preset: 'custom' })
  window.server.on('PATCH /connections/{connection_id}', () => refusal(500, 'broken', 'That did not work.'))
  await user.selectOptions(screen.getByRole('combobox', { name: 'Protocol' }), 'Gemini')
  expect(await screen.findByText('That did not work.')).toBeTruthy()
  expect(screen.getByRole<HTMLSelectElement>('combobox', { name: 'Protocol' }).value).toBe('openai-chat')
})

test('headers are saved once every line is one', async () => {
  const user = await open({ preset: 'custom' })
  await user.click(screen.getAllByRole('button', { name: 'Change' }).at(-1)!)
  const dialog = within(screen.getByRole('dialog', { name: 'Headers' }))
  await user.type(dialog.getByLabelText('Sent with every request'), 'X-Team')
  await user.click(dialog.getByRole('button', { name: 'Save' }))
  expect(dialog.getByText('Write one header per line, with a colon after its name.')).toBeTruthy()
  await user.type(dialog.getByLabelText('Sent with every request'), ': blue')
  await user.click(dialog.getByRole('button', { name: 'Save' }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Headers' })).toBeNull())
  expect(sent()).toEqual([{ headers: { 'X-Team': 'blue' }, save_anyway: true }])
})

test('leaving the headers empty removes those there are, and a refusal keeps the dialog open', async () => {
  const user = await open({ header_names: ['X-Team', 'X-Bed'] })
  window.server.on('PATCH /connections/{connection_id}', () => refusal(500, 'broken', 'That did not work.'))
  await user.click(screen.getAllByRole('button', { name: 'Change' }).at(-1)!)
  const dialog = within(screen.getByRole('dialog', { name: 'Headers' }))
  expect(dialog.getByText('These replace X-Team, X-Bed.')).toBeTruthy()
  await user.click(dialog.getByRole('button', { name: 'Remove all' }))
  expect(await dialog.findByText('That did not work.')).toBeTruthy()
  expect(sent()).toEqual([{ headers: {}, save_anyway: true }])
})

test('how much a model on this computer reads at once can be set, and left to Ollama again', async () => {
  const user = await open({ preset: 'ollama', protocol: 'ollama', local: true, base_url: 'http://localhost:11434', options: { extra_models: ['bean-1'] } })
  const context = () => screen.getByRole<HTMLSelectElement>('combobox', { name: 'Context' })
  await user.selectOptions(context(), '33k tokens')
  expect(context().value).toBe('32768')
  await user.selectOptions(context(), 'Usual')
  expect(context().value).toBe('')
  expect(sent()).toEqual([{ options: { extra_models: ['bean-1'], num_ctx: 32768 } }, { options: { extra_models: ['bean-1'] } }])
})

test('the address of a provider that is gone leads back to all of them', async () => {
  const user = await window.visit('/settings/models/other')
  expect(await screen.findByText('This provider is not connected any more.')).toBeTruthy()
  await user.click(screen.getByRole('link', { name: 'All providers' }))
  expect(await screen.findByRole('list', { name: 'Providers' })).toBeTruthy()
})

test('when the providers cannot be loaded, that is not taken for a provider that is gone', async () => {
  window.server.on('GET /connections', () => refusal(500, 'broken', 'That did not work.'))
  const user = await window.visit('/settings/models/conn')
  expect(await screen.findByText('That did not work.')).toBeTruthy()
  expect(screen.queryByText('This provider is not connected any more.')).toBeNull()
  window.server.on('GET /connections', [connection()])
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('heading', { name: 'Test' })).toBeTruthy()
})
