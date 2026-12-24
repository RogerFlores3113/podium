import { existsSync } from 'node:fs'
import { join } from 'node:path'
import { expect, messageBox, PYTHON, replies, send, test } from './podium'

const asking = 'A tool asks'

test.beforeEach(({ podium }) => podium.api('PATCH', '/settings', { tool_rules: { save_memory: 'ask' } }))

test('a tool that asks does not run before the answer, and then does what it showed', async ({ page, podium }) => {
  await page.goto('/')
  await send(page, 'use save_memory {"content": "Grows beans.", "category": "fact"}')
  const card = page.getByRole('group', { name: asking })
  await expect(card).toContainText('Grows beans.')
  expect(await podium.api('GET', '/memories')).toEqual([])

  await page.waitForTimeout(500) // a click right after it appeared could have been meant for something else
  await card.getByRole('button', { name: 'Allow once' }).click()
  await expect(replies(page)).toContainText('This is what I found')
  expect(await podium.api('GET', '/memories')).toMatchObject([{ content: 'Grows beans.' }])
})

test('a declined tool does nothing, and the model hears about it', async ({ page, podium, playground }) => {
  await page.goto('/')
  await send(page, 'use save_memory {"content": "Grows beans.", "category": "fact"}')
  await page.getByRole('group', { name: asking }).getByRole('button', { name: 'Decline' }).click()
  await expect(replies(page)).toContainText('This is what I found')
  expect(await podium.api('GET', '/memories')).toEqual([])
  const { seen } = await playground.requests()
  expect(JSON.stringify(seen.at(-1)!.messages.at(-1))).toContain('declined')
})

test('a tool server is added by pasting its command, and is only started once that was read', async ({ page, podium }) => {
  const journal = join(podium.folder, 'journal')
  const program = join(import.meta.dirname, '../../tests/mcp/servers/plain.py')
  await page.goto('/settings/tools')
  await page.getByRole('button', { name: 'Add server' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add server' })
  await dialog.getByRole('textbox').fill(`${PYTHON} ${program} '${JSON.stringify({ journal })}'`)
  await dialog.getByRole('button', { name: 'Continue' }).click()
  await expect(dialog).toContainText('This program will run on this computer')
  expect(existsSync(journal)).toBe(false)
  await dialog.getByRole('button', { name: 'Add and start' }).click()
  await expect(page.getByText('Will give back what it gets')).toBeVisible()
  expect(existsSync(journal)).toBe(true)

  await page.goto('/')
  await expect(messageBox(page)).toBeVisible()
  await send(page, 'use echo {"word": "beans"}')
  const card = page.getByRole('group', { name: asking })
  await expect(card).toContainText('beans')
  await page.waitForTimeout(500)
  await card.getByRole('button', { name: 'Allow once' }).click()
  await expect(replies(page)).toContainText('{"word": "beans"}')
})
