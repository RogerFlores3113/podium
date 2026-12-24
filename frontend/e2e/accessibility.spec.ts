import { AxeBuilder } from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, messageBox, modelButton, replies, send, test } from './podium'

/** Everything axe finds that keeps somebody from using the page. */
async function findings(page: Page): Promise<string[]> {
  await page.evaluate(async () => {
    const ending = document.getAnimations().filter(animation => animation.effect?.getComputedTiming().endTime !== Infinity)
    await Promise.allSettled(ending.map(animation => animation.finished)) // what is fading in cannot be read yet
  })
  const { violations } = await new AxeBuilder({ page }).analyze()
  const serious = violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')
  return serious.flatMap(({ id, nodes }) => nodes.map(({ target, failureSummary }) => `${id}: ${target.join(' ')}: ${failureSummary}`))
}

const RICH = `say # Beds

Some **bold** words, \`code\`, a [link](https://example.com) and a list:

- [x] Dig
- [ ] Sow

| Month | What |
|---|---|
| May | Beans |

\`\`\`python
def sow(beans: int) -> str:
    return f"{beans} beans"  # all of them
\`\`\`

> Beans need a pole.`

for (const colorScheme of ['light', 'dark'] as const) {
  test.describe(`in the ${colorScheme}`, () => {
    test.use({ colorScheme })

    test('a chat, its message box, menus and windows', async ({ page }) => {
      await page.goto('/')
      await expect(messageBox(page)).toBeVisible()
      expect(await findings(page), 'a new chat').toEqual([])
      await send(page, RICH)
      await expect(replies(page)).toHaveAttribute('aria-busy', 'false')
      await page.locator('.reply').hover()
      expect(await findings(page), 'a chat').toEqual([])
      await modelButton(page).click()
      expect(await findings(page), 'the model list').toEqual([])
      await page.keyboard.press('Escape')
      await page.keyboard.press('Control+k')
      expect(await findings(page), 'search').toEqual([])
      await page.keyboard.press('Escape')
      await send(page, 'fail 401')
      await expect(page.getByText('Playground needs a key.')).toBeVisible()
      expect(await findings(page), 'a failed reply').toEqual([])
    })

    test('a tool that asks', async ({ page, podium }) => {
      await podium.api('PATCH', '/settings', { tool_rules: { save_memory: 'ask' } })
      await page.goto('/')
      await send(page, 'use save_memory {"content": "Grows beans.", "category": "fact"}')
      await expect(page.getByRole('group', { name: 'A tool asks' })).toBeVisible()
      expect(await findings(page)).toEqual([])
    })

    test('the pages beside the chat', async ({ page, podium }) => {
      const project = await podium.api<{ id: string }>('POST', '/projects', { name: 'Garden' })
      await page.goto('/settings')
      await expect(page.getByRole('heading', { name: 'General' })).toBeVisible()
      const pages = await page.getByRole('navigation', { name: 'Settings' }).getByRole('link').evaluateAll(links => links.map(link => link.getAttribute('href')!))
      expect(pages.length).toBeGreaterThan(8)
      for (const path of [...pages, '/chats', '/files', '/projects', `/projects/${project.id}`]) {
        await page.goto(path)
        await expect(page.getByRole('heading').first()).toBeVisible()
        expect(await findings(page), path).toEqual([])
      }
    })
  })
}

test.describe('before anything is connected', () => {
  test.use({ ready: false })

  test('the first screen', async ({ page, podium }) => {
    await page.goto(podium.link)
    await expect(page.getByRole('heading', { name: 'Connect a model' })).toBeVisible()
    expect(await findings(page)).toEqual([])
  })
})
