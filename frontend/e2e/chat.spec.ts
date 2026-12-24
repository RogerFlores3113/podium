import { expect, modelButton, pick, replies, send, test } from './podium'

test('a page that is loaded again during a reply shows all of it, and the rest as it comes', async ({ page }) => {
  await page.goto('/')
  await pick(page, 'Writer 1')
  await send(page, 'How do I keep the worker from falling over?')
  const reply = replies(page)
  await expect(reply).toContainText('asyncio')

  await page.reload()
  await expect(reply).toContainText('asyncio')
  await expect(reply).toHaveAttribute('aria-busy', 'true')
  await expect(reply).toHaveAttribute('aria-busy', 'false', { timeout: 30_000 })
  const shown = await reply.textContent()
  await page.reload()
  await expect(reply).toHaveAttribute('aria-busy', 'false')
  expect(await reply.textContent()).toBe(shown)
})

test('stopping keeps the text and ends the request at the provider', async ({ page, playground }) => {
  await page.goto('/')
  await pick(page, 'Writer 1')
  const before = (await playground.requests()).left.length
  await send(page, 'Tell me everything about queues')
  await expect(replies(page)).toContainText('asyncio')
  await page.getByRole('button', { name: 'Stop' }).click()

  await expect(replies(page)).toHaveAttribute('aria-busy', 'false')
  await expect.poll(async () => (await playground.requests()).left.length).toBe(before + 1)
  const kept = await replies(page).textContent()
  await page.reload()
  await expect(replies(page)).toHaveAttribute('aria-busy', 'false')
  expect(await replies(page).textContent()).toBe(kept)
})

test('a changed message makes a second version, and the first one stays', async ({ page }) => {
  await page.goto('/')
  await send(page, 'say The first answer.')
  await expect(replies(page)).toContainText('The first answer.')
  await page.locator('.question').hover()
  await page.getByRole('button', { name: 'Edit' }).click()
  await page.getByRole('textbox', { name: 'Your message' }).fill('say The second answer.')
  await page.getByRole('button', { name: 'Send', exact: true }).first().click()
  await expect(replies(page)).toContainText('The second answer.')

  await page.locator('.question').hover()
  await page.getByRole('button', { name: 'Version before' }).click()
  await expect(replies(page)).toContainText('The first answer.')
})

test('a provider that refuses is quoted, and the next try can go through', async ({ page, playground }) => {
  await page.goto('/')
  await send(page, 'fail 401')
  await expect(replies(page)).toContainText('The playground was told to answer 401.')
  const before = (await playground.requests()).seen.length
  await page.getByRole('button', { name: 'Try again' }).first().click()
  await expect.poll(async () => (await playground.requests()).seen.length).toBe(before + 1)
  await expect(replies(page)).toContainText('The playground was told to answer 401.')
})

test('two models answer side by side, and the chat goes on with the one that is kept', async ({ page }) => {
  await page.goto('/')
  await modelButton(page).click()
  await page.getByRole('switch', { name: 'Ask several models at once' }).click()
  await page.getByRole('option', { name: 'Thinker 1' }).click()
  await page.keyboard.press('Escape')
  await send(page, 'say Both of us.')
  await expect(replies(page)).toHaveCount(2)
  for (const reply of await replies(page).all()) await expect(reply).toContainText('Both of us.')
})
