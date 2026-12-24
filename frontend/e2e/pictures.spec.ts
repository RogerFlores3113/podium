import { expect, replies, send, test } from './podium'

const wish = (input: Record<string, unknown>) => `use create_image ${JSON.stringify(input)}`

test('a picture is made in an ordinary chat, and changed there by its name', async ({ page, playground }) => {
  await page.goto('/')
  await send(page, wish({ prompt: 'A red fox in the snow', name: 'red-fox', shape: 'wide' }))
  const picture = page.getByRole('img', { name: 'red-fox.png' })
  await expect(picture).toBeVisible()
  await expect.poll(() => picture.evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight])).toEqual([1536, 1024])
  await expect(replies(page)).toContainText('The short version')

  await send(page, wish({ prompt: 'Give it a hat', name: 'fox-with-hat', pictures: ['red-fox.png'] }))
  await expect(page.getByRole('img', { name: 'fox-with-hat.png' })).toBeVisible()
  const { media } = await playground.requests()
  expect(media.at(-1)).toMatchObject({ model: 'paint-1', prompt: 'Give it a hat', image: ['picture-1.png', 'image/png', expect.any(Number)] })

  await page.reload()
  await expect(page.getByRole('img')).toHaveCount(2)
})

test('a picture that the provider refuses is told, and the chat goes on', async ({ page }) => {
  await page.goto('/')
  await send(page, wish({ prompt: 'refuse this', name: 'nothing' }))
  await expect(replies(page)).toContainText('This is what I found')
  await page.getByRole('button', { name: /did not work/ }).click()
  await expect(replies(page)).toContainText('The playground was told not to draw this.')
  await expect(page.getByRole('img')).toHaveCount(0)
})
