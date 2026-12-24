import { mkdir, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { expect, messageBox, replies, send, test } from './podium'

test('a module that is switched off leaves no button, no shortcut and no command', async ({ page }) => {
  await page.goto('/')
  await send(page, 'say Read me.')
  await expect(replies(page)).toContainText('Read me.')
  const address = page.url()
  await expect(page.getByRole('button', { name: 'Search the web' })).toBeVisible()

  await page.goto('/settings/modules')
  for (const name of ['Web search', 'Projects']) await page.getByRole('switch', { name, exact: true }).click()
  await page.goto(address)
  await expect(replies(page)).toContainText('Read me.')
  await expect(page.getByRole('button', { name: 'Search the web' })).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'Projects' })).toHaveCount(0)
  await page.keyboard.press('Control+k')
  await page.keyboard.type('project')
  await expect(page.getByRole('option')).toHaveText(['New chat about “project”'])
})

test('a file in the modules folder adds a command, without a build and only once it is switched on', async ({ page, podium }) => {
  await mkdir(join(podium.folder, 'modules'))
  await writeFile(
    join(podium.folder, 'modules', 'hello.js'),
    `export default ({ toast }) => ({ name: 'Hello', about: 'Says hello.', fills: {
      command: [{ id: 'hello', name: 'Say hello', keys: 'mod+shift+h', run: () => toast('Hello from my own file') }] } })`,
  )
  await page.goto('/')
  await expect(messageBox(page)).toBeVisible()
  await page.keyboard.press('Control+Shift+h')
  await expect(page.getByText('Hello from my own file')).toHaveCount(0)

  await page.goto('/settings/modules')
  await page.getByRole('switch', { name: 'hello.js' }).click()
  await expect(page.getByRole('switch', { name: 'Hello', exact: true })).toBeChecked() // it says its name itself
  await page.keyboard.press('Control+Shift+h')
  await expect(page.getByText('Hello from my own file')).toBeVisible()
})
