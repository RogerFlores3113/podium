import { expect, replies, send, test } from './podium'

test('a chat is dragged onto a project with the mouse, and taken back', async ({ page, podium }) => {
  await podium.api('POST', '/projects', { name: 'Garden' })
  await page.goto('/')
  await send(page, 'What grew best?')
  await expect(replies(page)).toContainText('The short version')
  const sidebar = page.getByRole('navigation', { name: 'Podium' })
  const garden = sidebar.getByRole('link', { name: 'Garden' })

  await sidebar.getByRole('link', { name: 'What grew best?' }).hover()
  await page.mouse.down()
  await garden.hover()
  await garden.hover() // browsers want two movements before they believe it
  await expect(garden).toHaveCSS('outline-style', 'solid')
  await page.mouse.up()
  await expect(garden).not.toHaveCSS('outline-style', 'solid')
  const place = page.getByRole('main').getByRole('link', { name: 'Garden' })
  await expect(place).toBeVisible() // above the chat
  await page.getByRole('button', { name: 'Undo' }).click()
  await expect(place).toHaveCount(0)
})
