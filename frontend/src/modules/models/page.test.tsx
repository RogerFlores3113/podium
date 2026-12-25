import { screen, waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { beforeEach, expect, test } from 'vitest'
import type { Connection } from '../../api/types'
import { someone } from '../../testing/people'
import { refusal } from '../../testing/server'
import { connection, model, withWindow } from '../../testing/window'

const window = withWindow()
const home = connection({ id: 'home', name: 'Home', models: [model('beans'), model('maker/peas')] })
const work = connection({ id: 'work', name: 'Work', models: [model('kale')] })
const shed = connection({ id: 'shed', name: 'Shed', models: [model('leeks')] })
let connections: Connection[]

beforeEach(() => {
  connections = [home, work, shed]
  window.server
    .on('GET /connections', () => connections)
    .on('PATCH /connections/{connection_id}', ({ path, body }) => {
      const id = path.split('/').at(-1)
      connections = connections.map(one => (one.id === id ? { ...one, ...body } : one))
      return connections.find(one => one.id === id)
    })
    .on('POST /connections/{connection_id}/load', null)
})

async function open(person = someone()) {
  const user = await window.visit('/settings/models', person)
  await screen.findByRole('list', { name: 'Providers' })
  return user
}
const lines = () => within(screen.getByRole('list', { name: 'Providers' })).getAllByRole('listitem')
const names = () => lines().map(line => within(line).getByRole('link').textContent)
const sent = () => window.server.to('PATCH /connections/{connection_id}').map(({ path, body }) => [path.split('/').at(-1), body])
const kept = () => window.server.to('PATCH /settings').map(({ body }) => body)
const field = (label: string) => screen.getByRole('button', { name: new RegExp(`^${label}:`) })

async function choose(user: UserEvent, item: string, provider: string) {
  await user.click(screen.getByRole('button', { name: `More for ${provider}` }))
  await user.click(screen.getByRole('menuitem', { name: item }))
}

test('without a provider the page says so, and asks for no default', async () => {
  connections = []
  await window.visit('/settings/models')
  expect(await screen.findByText('No provider is connected yet.')).toBeTruthy()
  expect(screen.queryByText('Defaults')).toBeNull()
})

test('someone who cannot connect models sees those there are, with nothing to change about them', async () => {
  await open(someone({}, { abilities: { connections: false, mcp_programs: false, modules: false } }))
  expect(screen.getByText('Sign in to an account to connect your own models.')).toBeTruthy()
  expect(lines()).toHaveLength(3)
  expect(screen.queryByRole('button', { name: 'Add provider' })).toBeNull()
  expect(screen.queryByRole('switch', { name: 'Use Home' })).toBeNull()
  expect(screen.queryByRole('button', { name: 'More for Home' })).toBeNull()
})

test('a provider moves one place down, and every place is saved', async () => {
  const user = await open()
  let answer = () => {}
  window.server.on('PATCH /connections/{connection_id}', () => new Promise(resolve => (answer = () => resolve(home))))
  await choose(user, 'Move down', 'Home')
  expect(names()).toEqual(['Work', 'Home', 'Shed'])
  connections = [work, home, shed]
  for (const count of [1, 2, 3]) {
    await waitFor(() => expect(sent()).toHaveLength(count))
    answer()
  }
  expect(sent()).toEqual([['work', { position: 0 }], ['home', { position: 1 }], ['shed', { position: 2 }]])
  await waitFor(() => expect(names()).toEqual(['Work', 'Home', 'Shed']))
})

test('the first provider cannot move up and the last one cannot move down', async () => {
  const user = await open()
  await choose(user, 'Move up', 'Home')
  await user.keyboard('{Escape}')
  await choose(user, 'Move down', 'Shed')
  expect(names()).toEqual(['Home', 'Work', 'Shed'])
  expect(sent()).toEqual([])
})

test('an order that could not be saved is taken back, and the reason is shown', async () => {
  const user = await open()
  window.server.on('PATCH /connections/{connection_id}', () => refusal(500, 'broken', 'That did not work.'))
  await choose(user, 'Move up', 'Shed')
  expect(await screen.findByText('That did not work.')).toBeTruthy()
  await waitFor(() => expect(names()).toEqual(['Home', 'Work', 'Shed']))
})

test('looking for new models counts them in the line of the provider', async () => {
  const user = await open()
  window.server.on('POST /connections/{connection_id}/refresh', () => {
    const more = { ...work, models: [model('kale'), model('chard')] }
    connections = [home, more, shed]
    return more
  })
  await choose(user, 'Look for new models', 'Work')
  expect(await within(lines()[1]!).findByText(/^2 models/)).toBeTruthy()
  expect(window.server.to('POST /connections/{connection_id}/refresh')[0]!.path).toContain('/work/')
})

test('a provider can be removed from its menu', async () => {
  const user = await open()
  window.server.on('DELETE /connections/{connection_id}', () => {
    connections = [home, shed]
    return null
  })
  await choose(user, 'Remove', 'Work')
  await user.click(within(screen.getByRole('dialog', { name: 'Remove Work?' })).getByRole('button', { name: 'Remove' }))
  await waitFor(() => expect(names()).toEqual(['Home', 'Shed']))
})

test('a key that does not work any more can be changed right there, other problems are only told', async () => {
  const wrong = (kind: string, message: string) => ({ last_error: { kind, message, detail: '' } })
  connections = [{ ...home, ...wrong('bad_key', 'The key was not accepted.') }, { ...work, ...wrong('unreachable', 'The server does not answer.') }]
  const user = await open()
  expect(within(lines()[1]!).getByText('The server does not answer.')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Change key' }))
  expect(within(screen.getByRole('dialog', { name: 'Home' })).getByLabelText('API key')).toBeTruthy()
})

test('the models of a provider that is switched off are not offered as a default', async () => {
  const user = await open()
  await user.click(screen.getByRole('switch', { name: 'Use Home' }))
  await user.click(field('New chats use'))
  expect(screen.getAllByRole('option').map(option => option.textContent)).toEqual([expect.stringMatching(/^kale/), expect.stringMatching(/^leeks/)])
})

test('a default for new chats is kept and loaded at once, and can be left to Podium again', async () => {
  const user = await open()
  expect(field('New chats use').textContent).toBe('The model used last')
  await user.click(field('New chats use'))
  await user.click(screen.getByRole('option', { name: /kale/ }))
  expect(screen.queryByRole('dialog', { name: 'New chats use' })).toBeNull()
  expect(field('New chats use').textContent).toBe('kale')
  expect(window.server.to('POST /connections/{connection_id}/load').map(({ path, body }) => [path, body])).toEqual([['/api/connections/work/load', { model_id: 'kale' }]])
  await user.click(screen.getByRole('button', { name: 'New chats use' }))
  await user.click(screen.getByRole('menuitem', { name: 'The model used last' }))
  expect(field('New chats use').textContent).toBe('The model used last')
  await waitFor(() => expect(kept()).toEqual([{ default_model: { connection_id: 'work', model_id: 'kale' } }, { default_model: null }]))
  expect(window.server.to('POST /connections/{connection_id}/load')).toHaveLength(1)
})

test('the model for small jobs is another choice, and says so by its whole name when it cannot be loaded', async () => {
  const user = await open(someone({ default_model: { connection_id: 'work', model_id: 'kale' } }))
  window.server.on('POST /connections/{connection_id}/load', () => refusal(500, 'broken', 'There is not enough memory.'))
  await user.click(field('Titles and memories use'))
  await user.click(screen.getByRole('option', { name: /peas/ }))
  expect(await screen.findByText('maker/peas could not be loaded. There is not enough memory.')).toBeTruthy()
  expect(kept()).toEqual([{ helper_model: { connection_id: 'home', model_id: 'maker/peas' } }])
  expect(field('New chats use').textContent).toBe('kale')
  expect(field('Titles and memories use').textContent).toBe('maker/peas')
})

test('a second click on the field closes the list and changes nothing', async () => {
  const user = await open()
  await user.click(field('New chats use'))
  expect(field('New chats use').getAttribute('aria-expanded')).toBe('true')
  await user.click(field('New chats use'))
  expect(screen.queryByRole('dialog', { name: 'New chats use' })).toBeNull()
  expect(kept()).toEqual([])
})

test('search by meaning offers only models made for it, and is left out where there is none', async () => {
  connections = [home, { ...work, models: [model('kale'), model('vectors', { kind: 'embedding' })] }]
  const user = await open()
  await user.click(field('Search by meaning uses'))
  expect(screen.getAllByRole('option')).toHaveLength(1)
  await user.click(screen.getByRole('option', { name: /vectors/ }))
  await waitFor(() => expect(kept()).toEqual([{ embedding_model: { connection_id: 'work', model_id: 'vectors' } }]))
})

test('pictures and dictation are left to a model made for them', async () => {
  connections = [home, { ...work, models: [model('paint', { kind: 'image' }), model('whisper', { kind: 'transcription' })] }]
  const user = await open(someone({ image_model: { connection_id: 'work', model_id: 'paint' } }))
  expect([field('Pictures use').textContent, field('Dictation uses').textContent]).toEqual(['paint', 'Nothing'])
  await user.click(field('Dictation uses'))
  await user.click(screen.getByRole('option', { name: /whisper/ }))
  await user.click(screen.getByRole('button', { name: 'Pictures use' }))
  await user.click(screen.getByRole('menuitem', { name: 'Nothing' }))
  await waitFor(() => expect(kept()).toEqual([{ transcription_model: { connection_id: 'work', model_id: 'whisper' } }, { image_model: null }]))
})

test('without a model for it there is no line about pictures, dictation or search by meaning', async () => {
  await open()
  expect(field('New chats use')).toBeTruthy()
  for (const use of ['Pictures use', 'Dictation uses', 'Search by meaning uses']) expect(screen.queryByText(use)).toBeNull()
})

test('a provider that only listens still has its line, and says how many models it has', async () => {
  connections = [{ ...work, models: [model('whisper', { kind: 'transcription' }), model('live', { kind: 'other' })] }]
  await open()
  expect(field('Dictation uses')).toBeTruthy()
  expect(screen.queryByText('New chats use')).toBeNull()
  expect(lines()[0]!.textContent).toContain('1 model')
})

test('what a provider was chosen for shows as soon as it is there, and goes with it', async () => {
  connections = [{ ...work, models: [model('kale'), model('paint', { kind: 'image' })] }]
  const chosen = { image_model: { connection_id: 'work', model_id: 'paint' } }
  window.server.on('POST /connections/{connection_id}/refresh', () => connections[0]!).on('GET /me', someone(chosen))
  const user = await open()
  expect(field('Pictures use').textContent).toBe('Nothing')
  await choose(user, 'Look for new models', 'Work')
  await waitFor(() => expect(field('Pictures use').textContent).toBe('paint'))
  window.server.on('DELETE /connections/{connection_id}', null).on('GET /me', someone())
  connections = [home]
  await choose(user, 'Remove', 'Work')
  await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }))
  await waitFor(() => expect(names()).toEqual(['Home']))
  expect(screen.queryByText('Pictures use')).toBeNull()
})

test('a default whose provider is gone reads as what happens now, and can still be cleared', async () => {
  const user = await open(someone({ default_model: { connection_id: 'gone', model_id: 'chard' } }))
  expect(field('New chats use').textContent).toBe('The model used last')
  await user.click(screen.getByRole('button', { name: 'New chats use' }))
  await user.click(screen.getByRole('menuitem', { name: 'The model used last' }))
  await waitFor(() => expect(kept()).toEqual([{ default_model: null }]))
})

test('providers that could not be loaded can be asked for again', async () => {
  window.server.on('GET /connections', () => refusal(500, 'broken', 'That did not work.'))
  const user = await window.visit('/settings/models')
  expect(await screen.findByText('That did not work.')).toBeTruthy()
  expect(screen.queryByText('No provider is connected yet.')).toBeNull()
  window.server.on('GET /connections', [home])
  await user.click(screen.getByRole('button', { name: 'Try again' }))
  expect(await screen.findByRole('link', { name: 'Home' })).toBeTruthy()
})
