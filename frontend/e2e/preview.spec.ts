import { createServer, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'
import { expect, replies, send, test } from './podium'

/** Somewhere on the internet, as far as the page can tell. */
let outside: Server
let heard: string[]

test.beforeEach(async () => {
  heard = []
  outside = createServer((request, response) => {
    heard.push(request.url!)
    response.setHeader('Access-Control-Allow-Origin', '*').end('hello')
  })
  outside.on('upgrade', (request, socket) => {
    heard.push(request.url!)
    socket.destroy()
  })
  await new Promise<void>(listening => outside.listen(0, '127.0.0.1', listening))
})

test.afterEach(() => new Promise(closed => outside.close(closed)))

/** Tries every way out it can think of, and writes down which of them worked. */
const PAGE = (address: string) => `<!doctype html><title>Nosy</title><p id=p>Working</p><script>
const out = '${address}'
const tries = {
  fetch: () => fetch(out + '/fetch'),
  beacon: () => { navigator.sendBeacon(out + '/beacon'); throw 0 }, // says yes in any case, so the other side has to be asked
  picture: () => new Promise((yes, no) => Object.assign(new Image(), { onload: yes, onerror: no, src: out + '/picture' })),
  socket: () => new Promise((yes, no) => Object.assign(new WebSocket(out.replace('http', 'ws') + '/socket'), { onopen: yes, onerror: no })),
  script: () => new Promise((yes, no) => document.head.append(Object.assign(document.createElement('script'), { onload: yes, onerror: no, src: out + '/script' }))),
  podium: () => fetch(location.origin + '/api/health'),
  session: () => localStorage.getItem('podium.session') || Promise.reject(),
  window: () => parent.document.title,
}
const worked = []
Promise.all(Object.entries(tries).map(async ([name, attempt]) => { try { await attempt(); worked.push(name) } catch {} }))
  .then(() => { p.textContent = 'Reached: ' + (worked.join(', ') || 'nothing') })
</script>`

test('a page that a model wrote runs, but reaches neither the network nor Podium', async ({ page, podium }) => {
  const address = `http://127.0.0.1:${(outside.address() as AddressInfo).port}`
  await page.goto('/')
  await send(page, `say Here you are:\n\n\`\`\`html\n${PAGE(address).replaceAll('location.origin', `'${podium.address}'`)}\n\`\`\``)
  await expect(replies(page)).toHaveAttribute('aria-busy', 'false')
  await page.getByRole('button', { name: 'Preview' }).click()
  await expect(page.frameLocator('iframe.sandbox').locator('#p')).toHaveText('Reached: nothing')
  expect(heard).toEqual([])
})

test('a page that leaves for another address takes nothing with it', async ({ page }) => {
  const address = `http://127.0.0.1:${(outside.address() as AddressInfo).port}`
  await page.goto('/')
  await send(page, `say \`\`\`html\n<p>Off I go</p><script>setTimeout(() => location.href = '${address}/left?with=words', 50)</script>\n\`\`\``)
  await page.getByRole('button', { name: 'Preview' }).click()
  await page.waitForTimeout(1000)
  expect(heard).toEqual([])
})
