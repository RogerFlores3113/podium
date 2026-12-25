import { expect, messageBox, replies, send, test } from './podium'

test.use({ ready: false })

test('somebody who just installed Podium connects a model and gets an answer', async ({ page, podium, playground }) => {
  await page.goto(podium.link)
  await expect(page.getByRole('heading', { name: 'Connect a model' })).toBeVisible()
  await page.getByRole('button', { name: 'any other address' }).click()
  await page.getByRole('textbox', { name: 'Address' }).fill(`${playground.address}/v1`)
  await page.getByRole('button', { name: 'Connect', exact: true }).click()

  await expect(messageBox(page)).toBeFocused()
  await send(page, 'My queue keeps growing. What can I do?')
  await expect(replies(page)).toContainText('keep the queue bounded and let the producer wait when it is full.')
  await expect(page.getByRole('navigation', { name: 'Podium' }).getByRole('link', { name: 'Bounded queues' })).toBeVisible()
})

test('nobody gets in without the link that the start prints, and it works for one browser only', async ({ page, podium, browser }) => {
  await page.goto(podium.address)
  await expect(messageBox(page)).toHaveCount(0)
  expect((await page.request.get(`${podium.address}/api/chats`)).status()).toBe(401)

  await page.goto(podium.link)
  await expect(page.getByRole('heading', { name: 'Connect a model' })).toBeVisible()
  const other = await browser.newPage()
  await other.goto(podium.link)
  await expect(other.getByText('podium open')).toBeVisible()
  await other.close()
})
