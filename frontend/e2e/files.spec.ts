import type { Page } from '@playwright/test'
import { expect, messageBox, replies, send, test } from './podium'

async function attach(page: Page, name: string, text: string): Promise<void> {
  const chooser = page.waitForEvent('filechooser')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Add photos and files' }).click()
  await (await chooser).setFiles({ name, mimeType: 'text/plain', buffer: Buffer.from(text) })
  await expect(attached(page)).toContainText(/\d+ B/) // Podium has it
}

const attached = (page: Page) => page.getByRole('list', { name: 'Goes along with the message' })

test('a file of one chat is used again in another, and is listed where it came last', async ({ page, playground }) => {
  await page.goto('/')
  await attach(page, 'harvest.csv', 'crop,kg\nbeans,12\n')
  await send(page, 'What grew best?')
  await expect(replies(page)).toContainText('The short version')

  await page.getByRole('button', { name: 'New chat' }).click()
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Add an earlier file' }).click()
  const files = page.getByRole('dialog', { name: 'Earlier files' })
  await expect(files.getByRole('option')).toHaveCount(1)
  await page.keyboard.type('HARV')
  await expect(files.getByRole('option')).toContainText('What grew best?')
  await page.keyboard.press('Enter')
  await expect(attached(page)).toContainText('harvest.csv17 B')
  await expect(messageBox(page)).toBeFocused()
  await page.keyboard.type('And how much of it?')
  await page.keyboard.press('Enter')
  await expect(replies(page)).toContainText('The short version')
  const { seen } = await playground.requests()
  expect(JSON.stringify(seen.at(-1)!.messages)).toMatch(/harvest\.csv.*beans,12.*And how much of it\?/)

  await page.getByRole('link', { name: 'Files' }).click()
  await page.getByText('From chats').click()
  const rows = page.getByRole('list', { name: 'Files' }).getByRole('listitem')
  await expect(rows).toHaveCount(1) // the same contents under the same name, where they came last
  await rows.getByRole('link', { name: 'And how much of it?' }).click()
  await page.getByRole('list', { name: 'Files' }).or(page.locator('article.question')).getByText('harvest.csv').click()
  await expect(page.getByRole('complementary', { name: 'harvest.csv' })).toContainText('beans')
})
