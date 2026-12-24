import { screen, waitFor, within } from '@testing-library/react'
import type { UserEvent } from '@testing-library/user-event'
import { beforeEach, expect, test } from 'vitest'
import type { Connection } from '../../api/types'
import { someone } from '../../testing/people'
import { refusal } from '../../testing/server'
import { Talk } from '../../testing/talk'
import { connection, model, withWindow } from '../../testing/window'

const window = withWindow()
const ref = (model_id: string) => ({ connection_id: 'conn', model_id })
const thinking = (efforts: string[], more: { default?: string; can_turn_off?: boolean } = {}) => ({ reasoning: { efforts, can_turn_off: false, ...more } })
let connections: Connection[]

beforeEach(() => {
  connections = [
    connection({
      models_at: new Date().toISOString(),
      models: [
        model('beans'),
        model('kale'),
        model('usual', thinking(['low', 'xhigh'], { default: 'low', can_turn_off: true })),
        model('open', thinking(['low', 'high'])),
        model('fixed', thinking([])),
      ],
    }),
  ]
  window.server.on('GET /connections', () => connections)
})

const button = () => screen.getByRole('button', { name: /^Model:/ })
const option = (name: RegExp) => screen.getByRole('option', { name })
const levels = () => screen.queryAllByRole('radio').map(level => level.parentElement!.textContent)
const several = () => screen.getByRole('switch', { name: 'Ask several models at once' })

async function open(default_model = 'beans', ui = {}): Promise<UserEvent> {
  const user = await window.visit('/', someone({ default_model: ref(default_model), ui }))
  await user.click(button())
  return user
}

/** What is asked for when a message goes out now. */
async function asked(user: UserEvent) {
  const talk = new Talk(window.server)
  await user.keyboard('{Escape}')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{Enter}')
  return (talk.asked.replies as { model: unknown; effort?: string | null }[]).map(({ model: from, effort }) => [from, effort ?? null])
}

test('the shortcut opens the list, and Escape closes it without a change', async () => {
  const user = await window.visit('/', someone({ default_model: ref('kale') }))
  await user.keyboard('{Control>}{Shift>}m{/Shift}{/Control}')
  expect(screen.getByRole('dialog', { name: 'Choose a model' })).toBeTruthy()
  await user.keyboard('{ArrowDown}{Escape}')
  expect(screen.queryByRole('dialog', { name: 'Choose a model' })).toBeNull()
  expect(button().textContent).toBe('kale')
})

test('after a choice the list is closed, and one can write on', async () => {
  const user = await open()
  await user.click(option(/kale/))
  expect(screen.queryByRole('dialog', { name: 'Choose a model' })).toBeNull()
  expect(document.activeElement).toBe(screen.getByRole('textbox', { name: 'Message' }))
  expect(button().textContent).toBe('kale')
})

test('a star puts a model first without choosing it, and takes it away again', async () => {
  const user = await open()
  await user.click(within(option(/kale/)).getByRole('button', { name: 'Add to favourites' }))
  const liked = within(screen.getByRole('group', { name: 'Favourites' }))
  expect(liked.getAllByRole('option').map(line => line.textContent)).toEqual(['kale'])
  expect(button().textContent).toBe('beans')
  await user.click(liked.getByRole('button', { name: 'Remove from favourites' }))
  expect(screen.queryByRole('group', { name: 'Favourites' })).toBeNull()
  await waitFor(() => expect(window.server.to('PATCH /settings').map(({ body }) => body)).toEqual([{ ui: { favourites: ['conn/kale'] } }, { ui: { favourites: [] } }]))
})

test('a search without a match says so, and Enter does nothing', async () => {
  const user = await open()
  await user.type(screen.getByRole('combobox', { name: 'Search models' }), 'qqq')
  expect(screen.getByText('No model is called that.')).toBeTruthy()
  await user.keyboard('{Enter}')
  expect(screen.getByRole('dialog', { name: 'Choose a model' })).toBeTruthy()
  expect(button().textContent).toBe('beans')
})

test('of many models of one provider the list says how many are left out', async () => {
  connections = [connection({ models: Array.from({ length: 30 }, (_, index) => model(`bean-${index}`)) })]
  await open('bean-0')
  expect(screen.getAllByRole('option')).toHaveLength(12)
  expect(screen.getByText('18 more. Search to find them.')).toBeTruthy()
})

test('of several models one can be taken away, but not the last', async () => {
  const user = await open()
  await user.click(several())
  await user.click(option(/kale/))
  expect(button().textContent).toBe('2 models')
  await user.click(option(/beans/))
  expect(button().textContent).toBe('kale')
  await user.click(option(/kale/))
  expect(button().textContent).toBe('kale')
  expect(await asked(user)).toEqual([[ref('kale'), null]])
})

test('several models are all asked, and asking one again keeps the first of them', async () => {
  const user = await open()
  await user.click(several())
  await user.click(option(/kale/))
  await user.click(several())
  expect(button().textContent).toBe('beans')
  await user.click(several())
  await user.click(option(/usual/))
  expect(await asked(user)).toEqual([[ref('beans'), null], [ref('usual'), null]])
})

test('how long to think is said in plain words, and the usual is sent as no wish at all', async () => {
  const user = await open('usual')
  expect(levels()).toEqual(['Off', 'Low', 'Extra high'])
  expect(screen.getByText('Low unless you choose')).toBeTruthy()
  await user.click(screen.getByRole('radio', { name: 'Extra high' }))
  expect(button().textContent).toBe('usualExtra high')
  await user.click(screen.getByRole('radio', { name: 'Low' }))
  expect(button().textContent).toBe('usual')
  expect(await asked(user)).toEqual([[ref('usual'), null]])
})

test('where the usual is not known it is a choice of its own, and Off is only there when it works', async () => {
  const user = await open('open')
  expect(levels()).toEqual(['As usual', 'Low', 'High'])
  expect(screen.getByRole<HTMLInputElement>('radio', { name: 'As usual' }).checked).toBe(true)
  await user.click(screen.getByRole('radio', { name: 'High' }))
  expect(await asked(user)).toEqual([[ref('open'), 'high']])
})

test('a model whose thinking cannot be set has no line about it, nor has one that does not think', async () => {
  const user = await open('fixed')
  expect(levels()).toEqual([])
  await user.click(option(/beans/))
  await user.click(button())
  expect(levels()).toEqual([])
})

test('choosing the same model again keeps how long it thinks, another one begins with its usual', async () => {
  const user = await open('open')
  await user.click(screen.getByRole('radio', { name: 'High' }))
  await user.click(option(/open/))
  expect(button().textContent).toBe('openHigh')
  await user.click(button())
  await user.click(option(/usual/))
  expect(button().textContent).toBe('usual')
})

test('the list leads to the page where models are managed', async () => {
  const user = await open()
  await user.click(screen.getByRole('button', { name: 'Manage models' }))
  expect(await screen.findByRole('heading', { name: 'Models' })).toBeTruthy()
  expect(location.pathname).toBe('/settings/models')
  expect(screen.queryByRole('dialog', { name: 'Choose a model' })).toBeNull()
})

test('opening the list looks for new models on this computer, and once a day everywhere else', async () => {
  const now = new Date().toISOString()
  const old = new Date(Date.now() - 25 * 3600_000).toISOString()
  connections = [
    connection({ id: 'conn', models_at: now, models: [model('beans')] }),
    connection({ id: 'old', name: 'Old', models_at: old, models: [model('kale')] }),
    connection({ id: 'here', name: 'Here', local: true, base_url: 'http://localhost:11434', models_at: now, models: [model('peas')] }),
  ]
  window.server.on('POST /connections/{connection_id}/refresh', ({ path }) => {
    if (path.includes('/old/')) return refusal(500, 'broken', 'That did not work.')
    connections = connections.map(one => (one.id === 'here' ? { ...one, models: [...one.models, model('leeks')] } : one))
    return connections[2]
  })
  await open()
  expect(await screen.findByRole('option', { name: /leeks/ })).toBeTruthy()
  expect(option(/kale/)).toBeTruthy()
  expect(window.server.to('POST /connections/{connection_id}/refresh').map(({ path }) => path)).toEqual(['/api/connections/old/refresh', '/api/connections/here/refresh'])
})
