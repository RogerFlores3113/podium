import { expect, messageBox, replies, send, test } from './podium'

test.skip(!process.env.PODIUM_TEST_POSTGRES, 'set PODIUM_TEST_POSTGRES to run this')
test.use({ mode: 'hosted', ready: false })

test('a guest chats with the model of the server until the limit is reached, and keeps what was written', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Try it as a guest' }).click()
  await send(page, 'say Welcome.')
  await expect(replies(page)).toContainText('Welcome.')
  await send(page, 'say Once more.')
  await expect(replies(page).last()).toContainText('Once more.')

  await send(page, 'say One too many.')
  await expect(page.getByText('Guests can ask for 2 replies. Sign in to go on.')).toBeVisible()
  await expect(messageBox(page)).toHaveValue('say One too many.')
  await expect(replies(page)).toHaveCount(2)

  await page.reload()
  await expect(replies(page)).toHaveCount(2)
})

test('a guest sees nothing of another guest, and nothing about the key', async ({ page, browser, podium }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Try it as a guest' }).click()
  await send(page, 'say A secret.')
  await expect(replies(page)).toContainText('A secret.')
  await page.goto('/settings/models')
  await expect(page.getByText('Podium', { exact: true }).first()).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'API key' })).toHaveCount(0)

  const other = await browser.newPage()
  await other.goto(podium.address)
  await other.getByRole('button', { name: 'Try it as a guest' }).click()
  await expect(messageBox(other)).toBeVisible()
  await expect(other.getByText('A secret.')).toHaveCount(0)
  await other.close()
})
