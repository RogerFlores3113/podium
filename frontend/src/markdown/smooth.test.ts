import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { Smoother } from './smooth'

let shown: string[]
beforeEach(() => {
  shown = []
  vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance', 'setTimeout', 'clearTimeout'] })
  vi.stubGlobal('matchMedia', () => ({ matches: false }))
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})
const smoother = () => new Smoother(text => shown.push(text))
const pass = (ms: number) => vi.advanceTimersByTime(ms)

test('steady text is shown on the next frame', () => {
  const smooth = smoother()
  for (const word of ['a', 'b', 'c']) {
    smooth.push(word)
    pass(17)
  }
  expect(shown).toEqual(['a', 'b', 'c'])
})

test('a clump is spread over several frames, and nothing gets lost', () => {
  const smooth = smoother()
  smooth.push('first')
  pass(120)
  const clump = 'x'.repeat(200)
  smooth.push(clump)
  pass(17)
  expect(shown.at(-1)!.length).toBeLessThan(100)
  pass(200)
  expect(shown.length).toBeGreaterThan(4)
  expect(shown.join('')).toBe(`first${clump}`)
})

test('flush shows the rest at once, and only once', () => {
  const smooth = smoother()
  smooth.push('first')
  pass(120)
  smooth.push('x'.repeat(100))
  smooth.flush()
  smooth.flush()
  pass(500)
  expect(shown.join('').length).toBe(105)
})

test('an emoji is never cut in half', () => {
  const smooth = smoother()
  smooth.push('a')
  pass(120)
  smooth.push('😀'.repeat(50))
  pass(500)
  for (const piece of shown) expect(piece.isWellFormed()).toBe(true)
})

test('a window nobody sees is updated once a second', () => {
  vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
  const smooth = smoother()
  for (let i = 0; i < 10; i++) {
    smooth.push('x')
    pass(50)
  }
  expect(shown).toEqual([])
  pass(600)
  expect(shown).toEqual(['xxxxxxxxxx'])
})
