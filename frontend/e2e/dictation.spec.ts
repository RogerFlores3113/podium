import { expect, findings, messageBox, test } from './podium'

// A microphone that beeps, and a browser that lets everybody use it.
test.use({ launchOptions: { args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] } })

const SAID = 'Water the beans tomorrow.' // what the playground hears in everything

for (const [where, local, name, mime] of [
  ['on this computer', true, 'recording.wav', 'audio/wav'],
  ['on the internet', false, 'recording.webm', 'audio/webm'],
] as const) {
  test(`what is said comes back from a model ${where} as words in the message box`, async ({ page, playground }) => {
    await page.route('**/api/connections', async route => {
      const answer = await route.fetch()
      await route.fulfill({ response: answer, json: ((await answer.json()) as object[]).map(connection => ({ ...connection, local })) })
    })
    await page.goto('/')
    await messageBox(page).fill('Note:')
    await page.getByRole('button', { name: 'Dictate' }).click()
    const line = page.getByRole('group', { name: 'Dictation' })
    await expect(line.getByRole('button', { name: 'Done' })).toBeFocused()
    await expect.poll(() => line.locator('.wave i').last().evaluate(bar => Number(getComputedStyle(bar).scale.split(' ')[1]))).toBeGreaterThan(0.1)
    expect(await findings(page)).toEqual([])
    await page.waitForTimeout(1000)
    await page.keyboard.press('Enter')
    await expect(messageBox(page)).toHaveValue(`Note: ${SAID}`)
    await expect(messageBox(page)).toBeFocused()
    await expect(line).toHaveCount(0)

    const { media } = await playground.requests()
    expect(media.at(-1)).toMatchObject({ model: 'listen-1', file: [name, mime, expect.any(Number)] })
    const [, , size] = media.at(-1)!.file as [string, string, number]
    expect(size).toBeGreaterThan(local ? 32_000 : 2_000)
  })
}
