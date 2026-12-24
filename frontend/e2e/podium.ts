/** What every test starts with: a Podium of its own with nothing in it, and a provider that only pretends. */

import { spawn, type ChildProcess } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer, type AddressInfo } from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { AxeBuilder } from '@axe-core/playwright'
import { test as base, expect, type Locator, type Page } from '@playwright/test'

const ROOT = join(import.meta.dirname, '../..')
export const PYTHON = process.env.PODIUM_PYTHON ?? join(ROOT, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')

/** One request as the provider got it. */
export interface Asked {
  model: string
  messages: { role: string; content: unknown }[]
  tools?: { function: { name: string } }[]
}

interface Requests {
  /** Of all chats, newest last. */
  seen: Asked[]
  /** When streams ended because nobody listened any more. */
  left: number[]
  /** For pictures and recordings, newest last. A file is its name, its type and its size. */
  media: Record<string, unknown>[]
}

export class Playground {
  constructor(readonly address: string) {}

  async requests(): Promise<Requests> {
    return (await fetch(`${this.address}/requests`)).json() as Promise<Requests>
  }
}

export class Podium {
  token = ''

  constructor(
    readonly address: string,
    /** Signs a browser in, once. A server for everybody has none. */
    readonly link: string,
    readonly folder: string,
  ) {}

  async signIn(): Promise<void> {
    const { token } = await this.api<{ token: string }>('POST', '/session', { code: this.link.split('#code=')[1] })
    this.token = token
  }

  async api<T>(method: string, path: string, body?: unknown): Promise<T> {
    const headers = { 'Content-Type': 'application/json', ...(this.token && { Authorization: `Bearer ${this.token}` }) }
    const response = await fetch(`${this.address}/api${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) })
    if (!response.ok) throw new Error(`${method} ${path} answered ${response.status}: ${await response.text()}`)
    return (response.status === 204 ? undefined : await response.json()) as T
  }
}

interface Options {
  /** On somebody's own computer, or on a server for everybody. */
  mode: 'local' | 'hosted'
  /** Whether the browser is signed in and the playground is connected when a test starts. */
  ready: boolean
}

interface Fixtures {
  podium: Podium
  /** Addresses the page asked for that are not Podium's own. */
  strangers: string[]
}

export const test = base.extend<Options & Fixtures, { playground: Playground }>({
  mode: ['local', { option: true }],
  ready: [true, { option: true }],

  playground: [
    async ({}, use) => {
      const port = await freePort()
      const running = start(['-m', 'tests.fakes.playground', '--port', String(port), '--delay', '4'])
      const address = `http://127.0.0.1:${port}`
      await untilItAnswers(`${address}/v1/models`, running)
      await use(new Playground(address))
      await stop(running)
    },
    { scope: 'worker' },
  ],

  podium: async ({ mode, ready, playground }, use) => {
    const folder = await mkdtemp(join(tmpdir(), 'podium-e2e-'))
    const port = await freePort()
    const program = mode === 'hosted' ? ['tests.fakes.hosted', '--provider', playground.address] : ['app.cli', '--no-browser']
    const running = start(['-m', ...program, '--port', String(port)], { PODIUM_DATA_DIR: folder })
    const link = mode === 'hosted' ? '' : await linkOf(running)
    const podium = new Podium(`http://127.0.0.1:${port}`, link, folder)
    await untilItAnswers(`${podium.address}/api/health`, running)
    if (ready) {
      await podium.signIn()
      await podium.api('POST', '/connections', { preset: 'custom', name: 'Playground', base_url: `${playground.address}/v1` })
      await podium.api('PATCH', '/settings', { name_chats: 'first_words' })
    }
    await use(podium)
    await stop(running)
    await rm(folder, { recursive: true, force: true })
  },

  baseURL: ({ podium }, use) => use(podium.address),

  storageState: ({ podium }, use) =>
    use({ cookies: [], origins: podium.token ? [{ origin: podium.address, localStorage: [{ name: 'podium.session', value: JSON.stringify(podium.token) }] }] : [] }),

  strangers: [
    async ({ page, podium }, use) => {
      const strangers: string[] = []
      page.on('request', request => {
        if (/^(https?|wss?):/.test(request.url()) && !request.url().startsWith(podium.address)) strangers.push(request.url())
      })
      page.on('requestfailed', request => {
        if (request.failure()?.errorText === 'csp') strangers.splice(strangers.indexOf(request.url()), 1) // it never left
      })
      await use(strangers)
      expect(strangers, 'the page asks nobody but Podium').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }

// ---- what people do ----

export const messageBox = (page: Page): Locator => page.getByRole('textbox', { name: 'Message' })
export const replies = (page: Page): Locator => page.locator('article.reply')

export async function send(page: Page, text: string): Promise<void> {
  await messageBox(page).fill(text)
  await page.keyboard.press('Enter')
}

/** Which model answers. The rest of the page is ready once it says so. */
export const modelButton = (page: Page): Locator => page.getByRole('button', { name: /^Model: / })

/** Choose a model by its name, as somebody with a mouse does. */
export async function pick(page: Page, name: string): Promise<void> {
  await modelButton(page).click()
  await page.getByRole('option', { name }).click()
}

/** Everything axe finds that keeps somebody from using the page. */
export async function findings(page: Page): Promise<string[]> {
  await page.evaluate(async () => {
    const ending = document.getAnimations().filter(animation => animation.effect?.getComputedTiming().endTime !== Infinity)
    await Promise.allSettled(ending.map(animation => animation.finished)) // what is fading in cannot be read yet
  })
  const { violations } = await new AxeBuilder({ page }).analyze()
  const serious = violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')
  return serious.flatMap(({ id, nodes }) => nodes.map(({ target, failureSummary }) => `${id}: ${target.join(' ')}: ${failureSummary}`))
}

// ---- processes ----

function start(args: string[], environment: Record<string, string> = {}): ChildProcess {
  if (!existsSync(PYTHON)) throw new Error(`There is no ${PYTHON}. Run "uv sync" first.`)
  // Keys that lie around on this computer would be found, and would make another Podium of it.
  const clean = Object.entries(process.env).filter(([name]) => name === 'PODIUM_TEST_POSTGRES' || !/^PODIUM_|_KEY$|_TOKEN$|_SECRET$/.test(name))
  return spawn(PYTHON, ['-u', ...args], { cwd: ROOT, env: { ...Object.fromEntries(clean), ...environment }, stdio: ['ignore', 'pipe', 'inherit'] })
}

async function stop(running: ChildProcess): Promise<void> {
  if (running.exitCode !== null) return
  const ended = new Promise(resolve => running.once('exit', resolve))
  running.kill()
  await ended
}

function linkOf(running: ChildProcess): Promise<string> {
  return new Promise((resolve, reject) => {
    let said = ''
    running.stdout!.on('data', (piece: Buffer) => {
      said += piece.toString()
      const link = /http:\/\/\S+#code=\S+/.exec(said)
      if (link) resolve(link[0])
    })
    running.once('exit', code => reject(new Error(`Podium ended with ${code}.\n${said}`)))
  })
}

async function untilItAnswers(address: string, running: ChildProcess): Promise<void> {
  const limit = Date.now() + 30_000
  while (Date.now() < limit && running.exitCode === null) {
    const answer = await fetch(address).catch(() => null)
    if (answer?.ok) return
    await new Promise(resolve => setTimeout(resolve, 20))
  }
  throw new Error(`Nothing answers at ${address}.`)
}

function freePort(): Promise<number> {
  return new Promise(resolve => {
    const server = createServer().listen(0, '127.0.0.1', () => {
      const { port } = server.address() as AddressInfo
      server.close(() => resolve(port))
    })
  })
}
