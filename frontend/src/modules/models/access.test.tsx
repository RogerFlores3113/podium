import { screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, test } from 'vitest'
import type { Connection } from '../../api/types'
import { refusal } from '../../testing/server'
import { connection, withWindow } from '../../testing/window'

const window = withWindow()
let connections: Connection[]

beforeEach(() => {
  connections = [connection()]
  window.server
    .on('GET /connections', () => connections)
    .on('PATCH /connections/{connection_id}', ({ body }) => {
      if (body.key === 'wrong' && !body.save_anyway) return refusal(422, 'bad_key', 'The key was not accepted.')
      if (body.base_url && !body.key) return refusal(422, 'key_needed', 'This is the address of another server. Enter the key for it.')
      return (connections = [connection({ base_url: body.base_url ?? connections[0]!.base_url, key_hint: '…9999' })])[0]
    })
})

const sent = () => window.server.to('PATCH /connections/{connection_id}').map(({ body }) => body)
const save = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Save' })

/** The dialog for the key and the address of the one connection there is. */
async function open(more: Partial<Connection> = {}) {
  connections = [connection(more)]
  const user = await window.visit('/settings/models/conn')
  await user.click((await screen.findAllByRole('button', { name: 'Change' }))[0]!)
  return { user, dialog: within(screen.getByRole('dialog', { name: 'Test' })) }
}

test('a new key is sent alone, and its end is shown afterwards', async () => {
  const { user, dialog } = await open()
  expect(save().disabled).toBe(true)
  await user.type(dialog.getByLabelText('API key'), 'k-9999')
  await user.click(save())
  expect(await screen.findByText('Ends in …9999')).toBeTruthy()
  expect(screen.queryByRole('dialog', { name: 'Test' })).toBeNull()
  expect(sent()).toEqual([{ key: 'k-9999' }])
})

test('blanks are neither a key nor another address', async () => {
  const { user, dialog } = await open()
  await user.type(dialog.getByLabelText('API key'), '  ')
  await user.type(dialog.getByLabelText('Address'), ' {Enter}')
  expect(save().disabled).toBe(true)
  await user.click(dialog.getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog', { name: 'Test' })).toBeNull()
  expect(sent()).toEqual([])
})

test('a refused key can be saved anyway', async () => {
  const { user, dialog } = await open()
  await user.type(dialog.getByLabelText('API key'), 'wrong{Enter}')
  expect(await dialog.findByText('The key was not accepted.')).toBeTruthy()
  await user.click(dialog.getByRole('button', { name: 'Save anyway' }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Test' })).toBeNull())
  expect(sent()).toEqual([{ key: 'wrong' }, { key: 'wrong', save_anyway: true }])
})

test('a refused key is only saved as long as it still stands there', async () => {
  const { user, dialog } = await open()
  await user.type(dialog.getByLabelText('API key'), 'wrong{Enter}')
  expect(await dialog.findByRole('button', { name: 'Save anyway' })).toBeTruthy()
  await user.clear(dialog.getByLabelText('API key'))
  expect(dialog.queryByText('The key was not accepted.')).toBeNull()
  expect(dialog.queryByRole('button', { name: 'Save anyway' })).toBeNull()
})

test('another server needs the key again, and there is no way around that', async () => {
  const { user, dialog } = await open()
  await user.clear(dialog.getByLabelText('Address'))
  await user.type(dialog.getByLabelText('Address'), 'https://new.example/v1')
  expect(dialog.getByText('A new address needs the key again.')).toBeTruthy()
  await user.click(save())
  expect(await dialog.findByText('This is the address of another server. Enter the key for it.')).toBeTruthy()
  expect(dialog.queryByRole('button', { name: 'Save anyway' })).toBeNull()
  await user.type(dialog.getByLabelText('API key'), 'k-1')
  await user.click(save())
  expect(await screen.findByText('https://new.example/v1')).toBeTruthy()
  expect(sent().at(-1)).toEqual({ base_url: 'https://new.example/v1', key: 'k-1' })
})

test('when Podium does not answer, what was typed stays and can be sent again', async () => {
  const { user, dialog } = await open()
  window.server.on('PATCH /connections/{connection_id}', () => {
    throw new TypeError('network error')
  })
  await user.type(dialog.getByLabelText('API key'), 'k-1{Enter}')
  expect(await dialog.findByText('Podium does not answer. Check that it is still running.')).toBeTruthy()
  expect(dialog.queryByRole('button', { name: 'Save anyway' })).toBeNull()
  expect(dialog.getByLabelText<HTMLInputElement>('API key').value).toBe('k-1')
  expect(save().disabled).toBe(false)
})

test('the field for the key says where the key comes from now', async () => {
  const { dialog } = await open({ key_env: 'BEAN_KEY' })
  expect(dialog.getByPlaceholderText('Now read from BEAN_KEY')).toBeTruthy()
  expect(screen.getByText('Read from BEAN_KEY every time')).toBeTruthy()
})
