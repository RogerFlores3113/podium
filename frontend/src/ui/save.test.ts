import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { save, saveBlob, saveText } from './save'

/** What the browser was told to download. */
let saved: { name: string; address: string }[]
const made = new Map<string, Blob>()
beforeEach(() => {
  saved = []
  made.clear()
  vi.useFakeTimers()
  vi.stubGlobal('URL', class extends URL {
    static override createObjectURL(blob: Blob) {
      const address = `blob:${made.size + 1}`
      made.set(address, blob)
      return address
    }
    static override revokeObjectURL(address: string) {
      made.delete(address)
    }
  })
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    saved.push({ name: this.download, address: this.href })
  })
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('what is at an address is saved under the name that was given', () => {
  save('Podium export.zip', 'https://podium.example/api/export')
  expect(saved).toEqual([{ name: 'Podium export.zip', address: 'https://podium.example/api/export' }])
})

test('a text is saved as it is, whatever letters are in it', async () => {
  saveText('beans.md', 'Größe: 5 µm\n要約')
  expect(saved).toEqual([{ name: 'beans.md', address: 'blob:1' }])
  expect(await made.get('blob:1')!.text()).toBe('Größe: 5 µm\n要約')
})

test('a file can still be read while the browser asks where to put it, and is let go later', () => {
  saveBlob('diagram.png', new Blob(['x'], { type: 'image/png' }))
  vi.advanceTimersByTime(30_000)
  expect([...made.keys()]).toEqual(['blob:1'])
  vi.advanceTimersByTime(60_000)
  expect(made.size).toBe(0)
})
