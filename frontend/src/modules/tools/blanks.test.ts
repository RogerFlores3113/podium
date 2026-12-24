import { expect, test } from 'vitest'
import type { FoundServer } from '../../api/schema'
import { filled, isReady } from './blanks'

const found = (more: Partial<FoundServer>): FoundServer => ({
  name: 'garden',
  command: null,
  args: [],
  cwd: null,
  env: {},
  url: null,
  headers: {},
  missing: [],
  warning: null,
  ...more,
})

test('typed values go where the page of the server had a placeholder', () => {
  const server = found({
    command: 'run',
    args: ['--in', '/Users/<you>/x', '<you>'],
    env: { TOKEN: '<token>', MODE: 'fast' },
    missing: [
      { name: 'you', field: 'args', key: null, placeholder: '<you>' },
      { name: 'TOKEN', field: 'env', key: 'TOKEN', placeholder: '<token>' },
    ],
  })
  expect(isReady(server, ['ann', ' '])).toBe(false)
  expect(isReady(server, ['ann', "a$&b$'"])).toBe(true)
  expect(filled(server, ['ann', "a$&b$'"])).toMatchObject({ args: ['--in', '/Users/ann/x', 'ann'], env: { TOKEN: "a$&b$'", MODE: 'fast' } })
  expect(server.env.TOKEN).toBe('<token>') // what was found stays as it is, to go back to
})

test('a header keeps the words around its placeholder, and so does an address', () => {
  const server = found({
    url: 'https://x.example/{team}/mcp',
    headers: { Authorization: 'Bearer {key}' },
    missing: [
      { name: 'team', field: 'url', key: null, placeholder: '{team}' },
      { name: 'key', field: 'headers', key: 'Authorization', placeholder: '{key}' },
    ],
  })
  expect(filled(server, ['blue', 'k1'])).toMatchObject({ url: 'https://x.example/blue/mcp', headers: { Authorization: 'Bearer k1' } })
})

test('a variable without a value can stay out', () => {
  const server = found({ command: 'run', env: { OPTIONAL: '' }, missing: [{ name: 'OPTIONAL', field: 'env', key: 'OPTIONAL', placeholder: '' }] })
  expect(isReady(server, [''])).toBe(true)
  expect(filled(server, ['']).env).toEqual({})
  expect(filled(server, ['1']).env).toEqual({ OPTIONAL: '1' })
})
