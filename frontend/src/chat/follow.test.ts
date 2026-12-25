import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { follow, type Follow } from './follow'

const WINDOW = 500
let resized: () => void
let steer: Follow
let heights: { above: number; row: number; below: number }
let scroller: HTMLElement
let row: HTMLElement
let heard: ReturnType<typeof vi.fn<(atEnd: boolean) => void>>

/** A scroller with a row in the middle of its content. jsdom has no layout, so this is all of it. */
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) {
      resized = callback
    }
    observe() {}
    disconnect() {
      resized = () => {}
    }
  })
  heights = { above: 1000, row: 100, below: 900 }
  scroller = document.createElement('div')
  row = document.createElement('p')
  const content = document.createElement('div')
  content.append(row)
  scroller.append(content)
  document.body.replaceChildren(scroller)
  let top = 0
  const all = () => heights.above + heights.row + heights.below
  Object.defineProperties(scroller, {
    clientHeight: { get: () => WINDOW },
    scrollHeight: { get: all },
    scrollTop: {
      get: () => top,
      set(wanted: number) {
        top = Math.max(0, Math.min(wanted, all() - WINDOW))
      },
    },
  })
  scroller.getBoundingClientRect = () => ({ top: 0, bottom: WINDOW }) as DOMRect
  content.getBoundingClientRect = () => ({ top: -top, bottom: all() - top }) as DOMRect
  row.getBoundingClientRect = () => ({ top: heights.above - top }) as DOMRect
  heard = vi.fn()
  steer = follow(scroller, content, heard)
})
afterEach(() => {
  steer.stop()
  getSelection()!.removeAllRanges()
  vi.unstubAllGlobals()
})

const offset = () => row.getBoundingClientRect().top
const gap = () => scroller.scrollHeight - scroller.scrollTop - WINDOW
const grow = (part: keyof typeof heights, by: number) => {
  heights[part] += by
  resized()
}
/** As a wheel, a finger or a key does it. */
const readerScrolls = (by: number) => {
  scroller.scrollTop += by
  scroller.dispatchEvent(new Event('scroll'))
}

test('at the end the chat follows what is written, until the reader moves up', () => {
  steer.toEnd()
  grow('below', 300)
  expect(gap()).toBe(0)
  readerScrolls(-200)
  grow('below', 300)
  expect(gap()).toBe(500)
  expect(heard).toHaveBeenLastCalledWith(false)
  readerScrolls(500)
  grow('below', 300)
  expect(gap()).toBe(0)
  expect(heard).toHaveBeenLastCalledWith(true)
})

test('a wheel that turns up lets go before anything has moved', () => {
  steer.toEnd()
  scroller.dispatchEvent(new WheelEvent('wheel', { deltaY: -1 }))
  grow('below', 300)
  expect(gap()).toBe(300)
})

test('nothing moves away under a selection', () => {
  steer.toEnd()
  row.textContent = 'Selected'
  getSelection()!.selectAllChildren(row)
  grow('below', 300)
  expect(gap()).toBe(300)
  getSelection()!.removeAllRanges()
  grow('below', 10)
  expect(gap()).toBe(0)
})

test('a message stays where it was put while older ones are added above it', () => {
  steer.stay(row, 100)
  expect(offset()).toBe(100)
  grow('above', 5000)
  expect(offset()).toBe(100)
  grow('below', 700)
  expect(offset()).toBe(100)
})

test('a message that is the first one gets its place as soon as there is something above it', () => {
  heights.above = 0
  steer.stay(row, 100)
  expect(offset()).toBe(0)
  grow('above', 5000)
  expect(offset()).toBe(100)
})

test('when messages get their real size, that is not taken for the reader moving', () => {
  steer.stay(row, 100)
  heights.above -= 400
  scroller.scrollTop -= 700 // the browser keeps something else in its place
  scroller.dispatchEvent(new Event('scroll'))
  resized()
  expect(offset()).toBe(100)
})

test('once the reader moves, the message is let go', () => {
  steer.stay(row, 100)
  readerScrolls(50)
  const before = scroller.scrollTop
  grow('above', 300)
  expect(scroller.scrollTop).toBe(before)
})
