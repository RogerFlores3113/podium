import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { isAnotherInFront, isInFront } from './front'
import type { News } from './tabs'

/** Another window with Podium. */
let other: BroadcastChannel
let heard: News[]
beforeEach(() => {
  heard = []
  other = new BroadcastChannel('podium')
  other.addEventListener('message', ({ data }: MessageEvent<News>) => heard.push(data))
})
afterEach(() => other.close())

function look({ hidden, focused }: { hidden: boolean; focused: boolean }): void {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(hidden)
  vi.spyOn(document, 'hasFocus').mockReturnValue(focused)
}
const answers = (change: (question: string) => string) =>
  other.addEventListener('message', ({ data }: MessageEvent<News>) => 'whoIsInFront' in data && other.postMessage({ inFront: change(data.whoIsInFront) }))

test.each([
  [false, true, true],
  [false, false, false],
  [true, true, false],
])('hidden %s and with the focus %s, somebody looks at the window: %s', (hidden, focused, expected) => {
  look({ hidden, focused })
  expect(isInFront()).toBe(expected)
})

test('another window that is looked at says so', async () => {
  answers(question => question)
  expect(await isAnotherInFront()).toBe(true)
})

test('without an answer to this very question, nobody is looking', async () => {
  answers(() => 'an older question')
  expect(await isAnotherInFront()).toBe(false)
  expect(heard).toHaveLength(1)
})

test('this window answers the others only while somebody looks at it', async () => {
  look({ hidden: false, focused: false })
  other.postMessage({ whoIsInFront: 'first' })
  await new Promise(resolve => setTimeout(resolve, 50))
  look({ hidden: false, focused: true })
  other.postMessage({ whoIsInFront: 'second' })
  await vi.waitFor(() => expect(heard).toEqual([{ inFront: 'second' }]))
})
