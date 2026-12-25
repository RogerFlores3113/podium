/**
 * The goals of docs/plans/podium-harness.md, section 7, that only a browser can check.
 *
 * What was measured is written to the console too: `npm run e2e -- --project performance`.
 */

import type { Page } from '@playwright/test'
import { expect, messageBox, pick, replies, send, test, type Podium } from './podium'

// The goals are for somebody's own computer. The machines of a CI service are slower, and shared with others.
const SLACK = process.env.CI ? 3 : 1

interface Seen {
  /** Times of the frames, in milliseconds. */
  frames: number[]
  /** How long each task took that held up the page. */
  long: number[]
  /** From a key to the frame that shows its letter. */
  keys: number[]
  /** When the text of the reply changed last, and when the next message could be sent. */
  written: number
  free: number
}
declare global {
  interface Window {
    seen: Seen
  }
}

/** Notes what a reader would feel, from inside the page. */
async function watch(page: Page): Promise<void> {
  await page.evaluate(() => {
    const seen: Seen = { frames: [], long: [], keys: [], written: 0, free: 0 }
    window.seen = seen
    new PerformanceObserver(list => list.getEntries().forEach(({ duration }) => seen.long.push(duration))).observe({ type: 'longtask' })
    const nextFrame = (at: number) => {
      seen.frames.push(at)
      requestAnimationFrame(nextFrame)
    }
    requestAnimationFrame(nextFrame)
    const afterFrame = (run: () => void) =>
      requestAnimationFrame(() => {
        const { port1, port2 } = new MessageChannel()
        port1.addEventListener('message', run)
        port1.start()
        port2.postMessage(null)
      })
    window.addEventListener('keydown', ({ timeStamp }) => afterFrame(() => seen.keys.push(performance.now() - timeStamp)), true)
    new MutationObserver(() => {
      const reply = [...document.querySelectorAll('article.reply')].at(-1)
      if (reply?.ariaBusy === 'true') seen.written = performance.now()
      else if (reply && seen.written && !seen.free) seen.free = performance.now()
    }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['aria-busy'] })
  })
}

const percentile = (values: number[], percent: number) => values.toSorted((a, b) => a - b)[Math.ceil((values.length * percent) / 100) - 1] ?? 0
const say = (what: string, value: number, unit: string) => process.stdout.write(`      ${what}: ${value.toFixed(1)} ${unit}\n`)

test('while a long reply is written the page runs smoothly and shows each typed letter at once', async ({ page }) => {
  test.setTimeout(60_000)
  await page.goto('/')
  await pick(page, 'Writer 1')
  await watch(page)
  await send(page, 'Explain how the pieces fit together')
  await expect(replies(page)).toHaveAttribute('aria-busy', 'true')
  const from = await page.evaluate(() => performance.now())
  await messageBox(page).pressSequentially('And what would you do if two of them were to fail at the same time?', { delay: 70 })
  await expect(replies(page)).toHaveAttribute('aria-busy', 'false', { timeout: 40_000 })

  const seen = await page.evaluate(() => window.seen)
  const frames = seen.frames.filter(at => at >= from && at <= seen.written)
  const perSecond = (frames.length / (seen.written - from)) * 1000
  const longest = Math.max(0, ...seen.long)
  const typing = percentile(seen.keys, 95)
  say('Frames a second', perSecond, '')
  say('Longest task', longest, 'ms')
  say('From a key to its letter, 95 % below', typing, 'ms')
  say('From the last word until the next message can go', seen.free - seen.written, 'ms')
  expect(perSecond).toBeGreaterThan(55 / SLACK)
  expect(longest).toBeLessThan(50 * SLACK)
  expect(typing).toBeLessThan(33 * SLACK)
  expect(seen.free - seen.written).toBeLessThan(50 * SLACK)
  expect(await messageBox(page).inputValue()).toBe('And what would you do if two of them were to fail at the same time?')
})

test('a chat with 500 messages shows its newest ones at once', async ({ page, podium }) => {
  await longChat(podium, 500)
  await page.goto('/')
  await expect(page.getByRole('link', { name: 'Five hundred' })).toBeVisible()
  await page.waitForTimeout(500) // the page has nothing left to load
  const took = await page.evaluate(async () => {
    const link = [...document.querySelectorAll<HTMLAnchorElement>('nav a')].find(({ textContent }) => textContent === 'Five hundred')!
    const began = performance.now()
    link.click()
    const isThere = () => {
      const last = [...document.querySelectorAll('article.reply')].at(-1)
      return last?.textContent.includes('Answer 249') && last.getBoundingClientRect().top < window.innerHeight
    }
    while (!isThere()) await new Promise(requestAnimationFrame)
    await new Promise(requestAnimationFrame) // that one shows it
    return performance.now() - began
  })
  say('Until the newest of 500 messages can be read', took, 'ms')
  expect(took).toBeLessThan(150 * SLACK)
})

/** Brought in the way somebody brings their chats from ChatGPT. */
async function longChat(podium: Podium, count: number): Promise<void> {
  const text = (at: number) => (at % 2 ? `Answer ${(at - 1) / 2}. Some **bold** words, \`code\`, and a list:\n\n- one\n- two\n\n\`\`\`python\nprint(${at})\n\`\`\`` : `Question ${at / 2}`)
  const nodes = Array.from({ length: count }, (_, at) => ({
    id: `n${at}`,
    parent: at ? `n${at - 1}` : null,
    children: at < count - 1 ? [`n${at + 1}`] : [],
    message: { id: `n${at}`, author: { role: at % 2 ? 'assistant' : 'user' }, create_time: 1_790_000_000 + at, content: { content_type: 'text', parts: [text(at)] } },
  }))
  const chat = { id: 'long', title: 'Five hundred', create_time: 1_790_000_000, update_time: 1_790_001_000, current_node: `n${count - 1}`, mapping: Object.fromEntries(nodes.map(node => [node.id, node])) }
  const form = new FormData()
  form.append('file', new Blob([JSON.stringify([chat])]), 'conversations.json')
  const sent = await fetch(`${podium.address}/api/imports`, { method: 'POST', headers: { Authorization: `Bearer ${podium.token}` }, body: form })
  expect(sent.ok, await sent.text()).toBe(true)
  await expect.poll(async () => (await podium.api<{ chats: unknown[] }>('GET', '/chats')).chats.length, { timeout: 30_000 }).toBe(1)
}
