import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  // FastAPI serves this folder, and the Python package carries it.
  build: {
    outDir: '../app/web',
    emptyOutDir: true,
    target: 'baseline-widely-available',
    assetsInlineLimit: 0, // fonts as data: addresses are not allowed by the content policy
  },
  // `npm run dev` next to a running `podium`.
  server: { proxy: { '/api': 'http://127.0.0.1:7635' } },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}', 'scripts/**/*.test.mjs'],
    setupFiles: ['src/testing/setup.ts'],
    restoreMocks: true,
    testTimeout: 20_000, // more than a test waits for something to appear, so that it can say what is missing
  },
})
