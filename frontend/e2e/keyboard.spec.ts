/** The mouse is not used in any of these. */

import { expect, messageBox, modelButton, replies, send, test } from './podium'

test('a reply is asked for and stopped', async ({ page, playground }) => {
  await page.goto('/')
  await expect(modelButton(page)).toBeVisible()
  await page.keyboard.press('Control+Shift+m')
  await page.keyboard.type('writer')
  await page.keyboard.press('Enter')
  await expect(modelButton(page)).toHaveText('Writer 1')
  await expect(messageBox(page)).toBeFocused()

  const before = (await playground.requests()).left.length
  await page.keyboard.type('Tell me about queues')
  await page.keyboard.press('Enter')
  await expect(replies(page)).toContainText('asyncio')
  await page.keyboard.press('Escape')
  await expect(replies(page)).toHaveAttribute('aria-busy', 'false')
  await expect.poll(async () => (await playground.requests()).left.length).toBe(before + 1)
})

test('an older chat is found by a word in it', async ({ page }) => {
  await page.goto('/')
  await send(page, 'say Runner beans need a pole.')
  await expect(replies(page)).toContainText('need a pole')
  const address = new RegExp(`^${page.url()}`)
  await page.keyboard.press('Control+Shift+o')
  await expect(replies(page)).toHaveCount(0)

  await page.keyboard.press('Control+k')
  await page.keyboard.type('runner pole')
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(address)
  await expect(replies(page)).toContainText('need a pole')
})

test('after a dialog was closed, what is typed goes into the message again', async ({ page }) => {
  await page.goto('/')
  await expect(messageBox(page)).toBeFocused()
  await page.keyboard.type('One ')
  await page.keyboard.press('Control+k')
  await page.keyboard.type('garden')
  await page.keyboard.press('Escape')
  await page.keyboard.type('two ')
  await page.keyboard.press('Control+k')
  await page.keyboard.type('new project')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('dialog', { name: 'New project' })).toBeVisible()
  await page.keyboard.press('Escape')
  await page.keyboard.type('three')
  await expect(messageBox(page)).toHaveValue('One two three')
})

test('a tool is allowed, and the next one declined', async ({ page, podium }) => {
  await podium.api('PATCH', '/settings', { tool_rules: { save_memory: 'ask' } })
  await page.goto('/')
  await send(page, 'use save_memory {"content": "Grows beans.", "category": "fact"}')
  await expect(page.getByRole('group', { name: 'A tool asks' })).toBeVisible()
  await page.waitForTimeout(500) // a key right after it appeared could have been meant for something else
  await page.keyboard.press('Control+Enter')
  await expect(replies(page)).toContainText('This is what I found')
  expect(await podium.api('GET', '/memories')).toHaveLength(1)

  await send(page, 'use save_memory {"content": "Grows peas.", "category": "fact"}')
  await page.getByRole('group', { name: 'A tool asks' }).getByRole('button', { name: 'Decline' }).focus()
  await page.keyboard.press('Enter')
  await expect(replies(page).last()).toContainText('This is what I found')
  expect(await podium.api('GET', '/memories')).toHaveLength(1)
  await page.keyboard.type('Thank you')
  await expect(messageBox(page)).toHaveValue('Thank you')
})

test('in a narrow window the sidebar opens over the page, leads somewhere and closes', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 800 })
  await page.goto('/')
  await expect(messageBox(page)).toBeFocused()
  const [show, hide] = [page.getByRole('button', { name: 'Show sidebar' }), page.getByRole('button', { name: 'Hide sidebar' })]
  await show.focus()
  await page.keyboard.press('Enter')
  await expect(hide).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(hide).toHaveCount(0)
  await expect(show).toBeFocused()

  await page.keyboard.press('Enter')
  await page.getByRole('link', { name: 'Files' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('heading', { name: 'Files' })).toBeVisible()
  await expect(hide).toHaveCount(0)
  await page.keyboard.press('Tab') // it goes on at the top of the new page
  await expect(show).toBeFocused()
})
