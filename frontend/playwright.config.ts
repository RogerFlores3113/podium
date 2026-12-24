import { defineConfig, devices } from '@playwright/test'

/**
 * The built interface in a real browser, against a real Podium and a provider that only pretends.
 *
 *     uv sync && npm run build && npm run e2e
 */
export default defineConfig({
  testDir: 'e2e',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  workers: 2,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { ...devices['Desktop Chrome'], viewport: { width: 1280, height: 800 }, trace: 'retain-on-failure' },
  projects: [
    { name: 'features', testIgnore: '**/performance.spec.ts' },
    // Alone, because the others would take the time that is measured. The computer can be busy with something else for a
    // moment, so it has more than one try: what is slow by itself is slow each time.
    { name: 'performance', testMatch: '**/performance.spec.ts', dependencies: ['features'], workers: 1, retries: 2 },
  ],
})
