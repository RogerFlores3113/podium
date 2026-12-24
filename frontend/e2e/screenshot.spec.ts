import { expect, messageBox, test } from './podium'

// A browser that shows a made-up screen, and lets everybody see it.
test.use({ launchOptions: { args: ['--use-fake-device-for-media-stream=display-media-type=window', '--use-fake-ui-for-media-stream'] } })

test('a screenshot goes into the message, and nothing looks at the screen afterwards', async ({ page }) => {
  await page.addInitScript(() => {
    const share = navigator.mediaDevices.getDisplayMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getDisplayMedia = async wishes => {
      const stream = await share(wishes)
      Object.assign(window, { shared: stream })
      return stream
    }
  })
  await page.goto('/')
  await page.getByRole('button', { name: 'Add', exact: true }).click()
  await page.getByRole('menuitem', { name: 'Take a screenshot' }).click()
  const pieces = page.getByRole('list', { name: 'Goes along with the message' })
  await expect(pieces).toContainText(/^Screenshot \d{4}-\d\d-\d\d \d\d\.\d\d\.\d\d\.png[\d.]+ KB$/)
  await expect(messageBox(page)).toBeFocused()
  const picture = pieces.locator('img')
  await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(100)
  const colours = await picture.evaluate((img: HTMLImageElement) => {
    const canvas = Object.assign(document.createElement('canvas'), { width: img.naturalWidth, height: img.naturalHeight })
    const pen = canvas.getContext('2d')!
    pen.drawImage(img, 0, 0)
    const { data } = pen.getImageData(0, 0, canvas.width, canvas.height)
    return new Set(new Uint32Array(data.buffer)).size
  })
  expect(colours).toBeGreaterThan(1) // not a black picture
  expect(await page.evaluate(() => (window as unknown as { shared: MediaStream }).shared.getTracks().map(track => track.readyState))).toEqual(['ended'])
})
