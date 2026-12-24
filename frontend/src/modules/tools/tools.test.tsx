import { act, screen, within } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import type { FoundServer, ServerOut } from '../../api/schema'
import { someone } from '../../testing/people'
import { refusal, settled } from '../../testing/server'
import { Talk } from '../../testing/talk'
import { withWindow } from '../../testing/window'
import { server, tool } from './testing'

const window = withWindow()
const builtIn = (name: string, more = {}) => ({ name, title: name, description: `About ${name}.`, rule: 'allow', usual: 'allow', missing: null, ...more })
let servers: ServerOut[]

beforeEach(() => {
  servers = [server({ tools: [tool('water'), tool('weed', { read_only: true })] })]
  window.server
    .on('GET /mcp/servers', () => servers)
    .on('GET /tools', [builtIn('web_search'), builtIn('run_python', { usual: 'ask', missing: 'Add a key for E2B first.' })])
    .on('GET /search-engines', [])
    .on('GET /secrets', [])
    .on('PATCH /mcp/servers/{server_id}', ({ body }) => (servers = [{ ...servers[0]!, ...body }])[0])
})

const found = (more: Partial<FoundServer> = {}): FoundServer => ({
  name: 'garden',
  command: 'npx',
  args: ['-y', 'garden-mcp', 'my beds'],
  cwd: null,
  env: {},
  url: null,
  headers: {},
  missing: [],
  warning: null,
  ...more,
})

test('a server is added from pasted text, after the person has seen the whole command', async () => {
  servers = []
  window.server
    .on('POST /mcp/servers/read', [found({ missing: [{ name: 'GARDEN_TOKEN', field: 'env', key: 'GARDEN_TOKEN', placeholder: '' }] })])
    .on('POST /mcp/servers', () => (servers = [server({ state: 'starting' })])[0])
  const user = await window.visit('/settings/tools')
  expect(await screen.findByText(/No tool server yet/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Add server' }))
  await user.type(screen.getByLabelText("Paste what the server's page shows"), 'npx -y garden-mcp "my beds"')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(window.server.to('POST /mcp/servers')).toEqual([])
  expect(await screen.findByText('npx -y garden-mcp "my beds"')).toBeTruthy()
  await user.type(screen.getByLabelText('GARDEN_TOKEN'), 'g-1')
  await user.click(screen.getByRole('button', { name: 'Add and start' }))
  expect(window.server.to('POST /mcp/servers')[0]!.body).toEqual({ ...sent(), confirmed: true })
  expect(location.pathname).toBe('/settings/tools/s1')
})
const sent = () => ({ name: 'garden', command: 'npx', args: ['-y', 'garden-mcp', 'my beds'], cwd: null, env: { GARDEN_TOKEN: 'g-1' }, url: null, headers: {} })

test('everything that decides what a program does is shown first, even what cannot be seen', async () => {
  window.server.on('POST /mcp/servers/read', [
    found({ args: ['a\nb', 'x\u202ey', 'say "hi"'], cwd: '/srv/garden', env: { NODE_OPTIONS: '--require /tmp/x.js' }, warning: 'Part of it is not what it looks like.' }),
  ])
  const user = await window.visit('/settings/tools')
  await user.click(await screen.findByRole('button', { name: 'Add server' }))
  await user.type(screen.getByLabelText("Paste what the server's page shows"), 'x')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect((await screen.findByText(/^npx/)).textContent).toBe('npx "a\\nb" "x\\u{202e}y" "say \\"hi\\""\nin /srv/garden\nNODE_OPTIONS=--require /tmp/x.js')
  expect(screen.getByText('Part of it is not what it looks like.')).toBeTruthy()
})

test('text without a server in it gets the sentence of the server, and stays to be corrected', async () => {
  window.server.on('POST /mcp/servers/read', () => refusal(422, 'invalid', 'Podium found no tool server in this text.'))
  const user = await window.visit('/settings/tools')
  await user.click(await screen.findByRole('button', { name: 'Add server' }))
  await user.type(screen.getByLabelText("Paste what the server's page shows"), 'hello')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('Podium found no tool server in this text.')).toBeTruthy()
  expect(screen.getByLabelText<HTMLTextAreaElement>("Paste what the server's page shows").value).toBe('hello')
})

test('several servers in one text are added one by one', async () => {
  servers = []
  window.server
    .on('POST /mcp/servers/read', [found(), found({ name: 'shed', command: null, args: [], url: 'https://shed.example/mcp' })])
    .on('POST /mcp/servers', ({ body }) => server({ id: body.name }))
  const user = await window.visit('/settings/tools')
  await user.click(screen.getByRole('button', { name: 'Add server' }))
  await user.type(screen.getByLabelText("Paste what the server's page shows"), 'two')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByRole('dialog', { name: '2 servers' })).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Add and start' }))
  await user.click(await screen.findByRole('button', { name: 'Add' }))
  expect(window.server.to('POST /mcp/servers').map(({ body }) => body.name)).toEqual(['garden', 'shed'])
  expect(screen.queryByRole('dialog')).toBeNull()
})

test('after one of several was added, another text shows all of its servers', async () => {
  window.server
    .on('POST /mcp/servers/read', ({ body }) => (body.text === 'two' ? [found(), found({ name: 'shed' })] : [found({ name: 'barn', args: ['barn-mcp'] })]))
    .on('POST /mcp/servers', ({ body }) => server({ id: body.name }))
  const user = await window.visit('/settings/tools')
  await user.click(screen.getByRole('button', { name: 'Add server' }))
  await user.type(screen.getByLabelText("Paste what the server's page shows"), 'two')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  await user.click((await screen.findAllByRole('button', { name: 'Add and start' }))[0]!)
  await user.click(await screen.findByRole('button', { name: 'Back' }))
  const text = screen.getByLabelText("Paste what the server's page shows")
  await user.clear(text)
  await user.type(text, 'one')
  await user.click(screen.getByRole('button', { name: 'Continue' }))
  expect(await screen.findByText('npx barn-mcp')).toBeTruthy()
})

test('a server that is starting is looked at again until it is ready', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  servers = [server({ state: 'starting' })]
  await window.visit('/settings/tools')
  expect(await screen.findByText('Starting…')).toBeTruthy()
  servers = [server({ tools: [tool('water')] })]
  await act(() => vi.advanceTimersByTimeAsync(800))
  expect(screen.getByText('1 tool')).toBeTruthy()
  const asked = window.server.to('GET /mcp/servers').length
  await act(() => vi.advanceTimersByTimeAsync(3000))
  expect(window.server.to('GET /mcp/servers')).toHaveLength(asked)
  vi.useRealTimers()
})

test('each tool of a server has a rule, and all of them can be set at once', async () => {
  const user = await window.visit('/settings/tools/s1')
  await user.selectOptions(await screen.findByRole('combobox', { name: 'water' }), 'Off')
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[0]!.body).toEqual({ rules: { water: 'off' } })
  servers = [server({ tools: [tool('water'), tool('weed', { read_only: true })] })]
  await act(settled)
  await user.click(screen.getByRole('button', { name: 'All tools' }))
  await user.click(screen.getByRole('menuitem', { name: 'Always allow those that only read' }))
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[1]!.body).toEqual({ rules: { weed: 'allow' } })
})

test('after a search, a rule for all of them only counts for those that are listed', async () => {
  servers = [server({ tools: Array.from({ length: 20 }, (_, index) => tool(index < 2 ? `read_${index}` : `delete_${index}`)) })]
  const user = await window.visit('/settings/tools/s1')
  await user.type(await screen.findByLabelText('Search tools'), 'read_')
  await user.click(screen.getByRole('button', { name: 'All tools' }))
  await user.click(screen.getByRole('menuitem', { name: 'Always allow all of them' }))
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[0]!.body).toEqual({ rules: { read_0: 'allow', read_1: 'allow' } })
})

test('a program that changed is only started after the person agreed to exactly what is shown', async () => {
  servers = [server({ state: 'needs_ok', message: 'The command changed. Podium starts it after you have confirmed it again.', args: ['-y', 'other'], to_confirm: 'print-2' })]
  const user = await window.visit('/settings/tools/s1')
  expect(await screen.findAllByText('npx -y other')).toHaveLength(2)
  await user.click(screen.getByRole('button', { name: 'Allow and start' }))
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[0]!.body).toEqual({ confirmed: 'print-2' })
})

test('variables are changed without showing the saved ones', async () => {
  servers = [server({ env_names: ['TOKEN', 'OLD'] })]
  const user = await window.visit('/settings/tools/s1')
  await user.click(await screen.findByRole('button', { name: 'Change' }))
  const lines = screen.getByLabelText<HTMLTextAreaElement>('Variables')
  expect(lines.value).toBe('TOKEN=••••••\nOLD=••••••')
  await user.clear(lines)
  await user.type(lines, 'TOKEN=••••••\nNEW=1')
  await user.click(screen.getByRole('button', { name: 'Save and start' }))
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[0]!.body).toEqual({ env: { OLD: null, NEW: '1' }, cwd: null, confirmed: 'print-1' })
  expect(window.server.to('POST /mcp/servers/read')).toEqual([])
})

test('a new command is read by the server, and an address does not take its place', async () => {
  window.server.on('POST /mcp/servers/read', ({ body }) => [body.text.startsWith('http') ? found({ command: null, url: body.text }) : found({ args: ['new'] })])
  const user = await window.visit('/settings/tools/s1')
  await user.click(await screen.findByRole('button', { name: 'Change' }))
  const target = screen.getByLabelText('Program on this computer')
  await user.clear(target)
  await user.type(target, 'https://x.example/mcp')
  await user.click(screen.getByRole('button', { name: 'Save and start' }))
  expect(await screen.findByText('This is not a command. To use an address, add another server.')).toBeTruthy()
  await user.clear(target)
  await user.type(target, 'npx new')
  await user.click(screen.getByRole('button', { name: 'Save and start' }))
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[0]!.body).toMatchObject({ command: 'npx', args: ['new'] })
})

test('variables that stand in front of a new command are saved with it', async () => {
  servers = [server({ env_names: ['TOKEN'] })]
  window.server.on('POST /mcp/servers/read', [found({ args: ['new'], env: { TOKEN: 't-2', PORT: '1' } })])
  const user = await window.visit('/settings/tools/s1')
  await user.click(await screen.findByRole('button', { name: 'Change' }))
  const target = screen.getByLabelText('Program on this computer')
  await user.clear(target)
  await user.type(target, 'TOKEN=t-2 PORT=1 npx new')
  await user.click(screen.getByRole('button', { name: 'Save and start' }))
  expect(window.server.to('PATCH /mcp/servers/{server_id}')[0]!.body).toMatchObject({ command: 'npx', args: ['new'], env: { TOKEN: 't-2', PORT: '1' } })
})

test('signing in leaves for the page of the service, and coming back finishes it', async () => {
  const open = vi.spyOn(globalThis.window, 'open').mockReturnValue(null)
  servers = [server({ command: null, url: 'https://garden.example/mcp', state: 'sign_in', message: 'Sign in to use it.' })]
  window.server
    .on('POST /mcp/servers/{server_id}/sign-in', { url: 'https://garden.example/authorize?x=1' })
    .on('POST /mcp/sign-in/finish', () => (servers = [{ ...servers[0]!, state: 'ready', signed_in: true }])[0])
  const user = await window.visit('/settings/tools/s1')
  await user.click(await screen.findByRole('button', { name: 'Sign in' }))
  expect(open).toHaveBeenCalledWith('https://garden.example/authorize?x=1', '_self')
  await window.visit('/sign-in/finish/abc?code=1&state=2')
  await screen.findAllByText('You are signed in to garden.')
  expect(window.server.to('POST /mcp/sign-in/finish')[0]!.body.address).toMatch(/\/sign-in\/finish\/abc\?code=1&state=2$/)
  expect(location.pathname).toBe('/settings/tools/s1')
})

test('a service that must know Podium first asks for the ID it gave out', async () => {
  const open = vi.spyOn(globalThis.window, 'open').mockReturnValue(null)
  servers = [server({ command: null, url: 'https://garden.example/mcp', state: 'sign_in' })]
  window.server.on('POST /mcp/servers/{server_id}/sign-in', ({ body }) =>
    body.client_id
      ? { url: 'https://garden.example/authorize' }
      : Response.json({ error: { kind: 'client_needed', message: 'Register an app there.', detail: '', redirect_uri: 'http://127.0.0.1:7635/sign-in/finish/abc' } }, { status: 409 }),
  )
  const user = await window.visit('/settings/tools')
  await user.click(await screen.findByRole('button', { name: 'Sign in' }))
  expect(await screen.findByText('http://127.0.0.1:7635/sign-in/finish/abc')).toBeTruthy()
  await user.type(screen.getByLabelText('Client ID'), 'podium-1{Enter}')
  expect(window.server.to('POST /mcp/servers/{server_id}/sign-in')[1]!.body).toEqual({ client_id: 'podium-1' })
  expect(open).toHaveBeenCalledOnce()
})

test('a mistyped client ID can be replaced, because Podium would send it again every time', async () => {
  const open = vi.spyOn(globalThis.window, 'open').mockReturnValue(null)
  servers = [server({ command: null, url: 'https://garden.example/mcp', state: 'sign_in' })]
  window.server.on('POST /mcp/servers/{server_id}/sign-in', { url: 'https://garden.example/authorize' })
  const user = await window.visit('/settings/tools/s1')
  await user.click(await screen.findByRole('button', { name: 'Change: Client ID' }))
  await user.type(screen.getByLabelText('Client ID'), 'podium-2{Enter}')
  expect(window.server.to('POST /mcp/servers/{server_id}/sign-in')[0]!.body).toEqual({ client_id: 'podium-2' })
  expect(open).toHaveBeenCalledOnce()
})

test('a sign-in that failed says why', async () => {
  window.server.on('POST /mcp/sign-in/finish', () => refusal(409, 'sign_in_failed', 'The sign-in was declined, so nothing changed.'))
  await window.visit('/sign-in/finish/abc?error=access_denied')
  expect(await screen.findByText('The sign-in was declined, so nothing changed.')).toBeTruthy()
  expect(screen.getByRole('link', { name: 'Back to the tools' })).toBeTruthy()
})

test('the rule of a built-in tool is saved, and one that lacks something says what', async () => {
  const user = await window.visit('/settings/tools')
  const list = within(await screen.findByRole('list', { name: 'Built-in tools' }))
  expect(list.getByText('Add a key for E2B first.')).toBeTruthy()
  await user.selectOptions(list.getByRole('combobox', { name: 'run_python' }), 'Always allow')
  expect(window.server.to('PATCH /settings')[0]!.body).toEqual({ tool_rules: { run_python: 'allow' } })
})

test('tools of a module that is switched off are not listed', async () => {
  await window.visit('/settings/tools', someone({ ui: { off: ['python'] } }))
  expect(await screen.findByRole('combobox', { name: 'web_search' })).toBeTruthy()
  expect(screen.queryByRole('combobox', { name: 'run_python' })).toBeNull()
})

test('a server can be left out of one chat', async () => {
  const talk = new Talk(window.server)
  const user = await window.visit('/')
  await user.click(screen.getByRole('button', { name: 'What this chat may use' }))
  const own = await screen.findByRole('switch', { name: 'garden' })
  await user.click(own)
  expect(own.getAttribute('aria-checked')).toBe('false')
  await user.keyboard('{Escape}')
  await user.type(screen.getByRole('textbox', { name: 'Message' }), 'Hi{Enter}')
  expect(talk.asked.options.off).toEqual(['mcp:s1'])
})
