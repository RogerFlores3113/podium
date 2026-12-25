import { expect, messageBox, replies, send, test } from './podium'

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

test('a picture can be copied, downloaded, and changed from the buttons on it', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await page.goto('/')
  await send(page, wish({ prompt: 'A red fox in the snow', name: 'red-fox', shape: 'wide' }))
  await expect(replies(page)).toContainText('The short version')
  const actions = page.getByRole('toolbar', { name: 'Picture' })
  await expect(actions).toHaveCSS('opacity', '0')
  await page.getByRole('img', { name: 'red-fox.png' }).hover()
  await expect(actions).toHaveCSS('opacity', '1')
  const [picture, bar] = await Promise.all([page.getByRole('img', { name: 'red-fox.png' }), actions].map(part => part.boundingBox()))
  expect([bar!.x > picture!.x, bar!.x + bar!.width < picture!.x + picture!.width]).toEqual([true, true])

  await actions.getByRole('button', { name: 'Copy' }).click()
  await expect(actions.getByRole('button', { name: 'Done' })).toBeVisible()
  const copied = () => page.evaluate(async () => {
    const [item] = await navigator.clipboard.read()
    const { width, height } = await createImageBitmap(await item!.getType('image/png'))
    return [item!.types, width, height]
  })
  expect(await copied()).toEqual([['image/png'], 1536, 1024])

  const file = page.waitForEvent('download')
  await actions.getByRole('button', { name: 'Download' }).click()
  expect((await file).suggestedFilename()).toBe('red-fox.png')

  await actions.getByRole('button', { name: 'Change this picture' }).click()
  await page.keyboard.type('add a hat')
  await expect(messageBox(page)).toHaveValue('Change red-fox.png: add a hat')
})

test('a picture that the provider refuses is told, and the chat goes on', async ({ page }) => {
  await page.goto('/')
  await send(page, wish({ prompt: 'refuse this', name: 'nothing' }))
  await expect(replies(page)).toContainText('This is what I found')
  await page.getByRole('button', { name: /did not work/ }).click()
  await expect(replies(page)).toContainText('The playground was told not to draw this.')
  await expect(page.getByRole('img')).toHaveCount(0)
})

for (const [shape, width, height] of [['tall', 90, 6000], ['flat', 6000, 30], ['small', 24, 24]] as const) {
  test(`a very ${shape} picture is large enough to be seen and opened`, async ({ page }) => {
    const body = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="100%" height="100%" fill="green"/></svg>`
    await page.route('**/api/files/*/content*', route => route.fulfill({ contentType: 'image/svg+xml', body }))
    await page.goto('/')
    await send(page, wish({ prompt: 'Something long', name: shape }))
    const picture = page.getByRole('img', { name: `${shape}.png` })
    await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBe(width)
    const box = (await picture.boundingBox())!
    expect(Math.min(box.width, box.height)).toBeGreaterThanOrEqual(40)
    expect(Math.max(box.width, box.height)).toBeLessThanOrEqual(420)
    await picture.click()
    await expect(page.getByRole('complementary', { name: `${shape}.png` })).toBeVisible()
  })
}
