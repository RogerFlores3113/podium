import { afterEach, expect, test, vi } from 'vitest'
import { readyToSend, sizeToSend } from './pictures'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

/** A browser that reads any picture as this large, and writes files of these sizes. */
function browser({ width, height, writes }: { width: number; height: number; writes: Record<string, number> }) {
  const picture = { width, height, close: vi.fn() }
  vi.stubGlobal('createImageBitmap', async () => picture)
  const drawn: number[][] = []
  const filled: unknown[][] = []
  const pen = {
    fillStyle: '',
    drawImage: (...values: number[]) => drawn.push(values.slice(1)),
    fillRect: (...values: number[]) => filled.push([pen.fillStyle, ...values]),
  }
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(pen as never)
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (done, type) {
    done(new Blob([new Uint8Array(writes[type!]!)], { type }))
  })
  return { picture, drawn, filled }
}
const file = (name: string, type: string, size: number) => new File([new Uint8Array(size)], name, { type })

test('a picture of a usual size goes as it is', async () => {
  expect(sizeToSend(1200, 800, 900_000)).toBeNull()
  const { picture } = browser({ width: 1200, height: 800, writes: {} })
  const photo = file('a.jpg', 'image/jpeg', 900_000)
  expect(await readyToSend(photo)).toBe(photo)
  expect(picture.close).toHaveBeenCalled()
})

test('a very large photo gets smaller and keeps its shape', async () => {
  expect(sizeToSend(8000, 6000, 9_000_000)).toEqual({ width: 2576, height: 1932 })
  expect(sizeToSend(20_000, 3, 100)).toEqual({ width: 2576, height: 1 })
  const { drawn } = browser({ width: 8000, height: 6000, writes: { 'image/jpeg': 800_000 } })
  const sent = await readyToSend(file('IMG 1.JPG', 'image/jpeg', 4_000_000))
  expect(drawn).toEqual([[0, 0, 2576, 1932]])
  expect(sent).toMatchObject({ name: 'IMG 1.JPG', type: 'image/jpeg', size: 800_000 })
})

test('a heavy picture is packed again even when it is not large', async () => {
  browser({ width: 2000, height: 2000, writes: { 'image/png': 6_000_000, 'image/jpeg': 700_000 } })
  expect(await readyToSend(file('noise.png', 'image/png', 6_000_000))).toMatchObject({ name: 'noise.jpg', type: 'image/jpeg' })
})

test('a screenshot keeps its sharp letters', async () => {
  browser({ width: 5120, height: 2880, writes: { 'image/png': 1_500_000, 'image/jpeg': 700_000 } })
  expect(await readyToSend(file('screen.png', 'image/png', 5_000_000))).toMatchObject({ name: 'screen.png', type: 'image/png', size: 1_500_000 })
})

test('a photo in a format that models do not know becomes one they know', async () => {
  browser({ width: 1000, height: 1000, writes: { 'image/jpeg': 300_000 } })
  expect(await readyToSend(file('IMG_2.HEIC', 'image/heic', 500_000))).toMatchObject({ name: 'IMG_2.jpg', type: 'image/jpeg' })
})

test('what this browser cannot read, and what is no photo, goes as it is', async () => {
  vi.stubGlobal('createImageBitmap', async () => {
    throw new DOMException('no', 'InvalidStateError')
  })
  const broken = file('a.heic', 'image/heic', 500)
  expect(await readyToSend(broken)).toBe(broken)
  const moving = file('cat.gif', 'image/gif', 9_000_000)
  expect(await readyToSend(moving)).toBe(moving)
})

test('what one could see through is white in a JPEG, and not black', async () => {
  const { drawn, filled } = browser({ width: 2000, height: 1000, writes: { 'image/webp': 1, 'image/jpeg': 700_000 } })
  await readyToSend(file('logo.webp', 'image/webp', 6_000_000))
  expect(filled).toEqual([['white', 0, 0, 2000, 1000]])
  expect(drawn).toHaveLength(1)
})

test('a PNG that stays one keeps what one can see through', async () => {
  const { filled } = browser({ width: 5120, height: 2880, writes: { 'image/png': 1_500_000 } })
  await readyToSend(file('logo.png', 'image/png', 5_000_000))
  expect(filled).toEqual([])
})
