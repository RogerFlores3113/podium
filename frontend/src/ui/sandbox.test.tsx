import { act, render } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { Sandbox, type PageNews } from './sandbox'

function show(page: { html: string; sites?: string[]; onNews?(news: PageNews): void }) {
  const { container, rerender } = render(<Sandbox title="Garden" {...page} />)
  const frame = () => container.querySelector('iframe')!
  const sent = vi.fn()
  const listen = () => (frame().contentWindow!.postMessage = sent)
  listen()
  const says = (data: unknown, source: unknown = frame().contentWindow) =>
    act(() => void window.dispatchEvent(new MessageEvent('message', { data, source: source as Window })))
  return { frame, sent, says, listen, show: (next: typeof page) => rerender(<Sandbox title="Garden" {...next} />) }
}

test('the page goes into a frame of its own that cannot be Podium, once it is ready', () => {
  const page = show({ html: '<h1>Beds</h1>' })
  expect(page.frame().getAttribute('sandbox')).toBe('allow-scripts allow-forms')
  expect(page.frame().getAttribute('src')).toBe('/preview')
  expect(page.sent).not.toHaveBeenCalled()
  page.says({ ready: true })
  expect(page.sent.mock.calls).toEqual([[{ html: '<h1>Beds</h1>' }, '*']])
})

test('a page that loads itself again gets its content again', () => {
  const page = show({ html: '<button onclick="location.reload()">' })
  page.says({ ready: true })
  page.says({ ready: true })
  expect(page.sent).toHaveBeenCalledTimes(2)
})

test('only the frame itself is listened to', () => {
  const onNews = vi.fn()
  const page = show({ html: '<p>', onNews })
  page.says({ ready: true }, window)
  page.says({ problem: 'made up' }, window)
  expect(page.sent).not.toHaveBeenCalled()
  expect(onNews).not.toHaveBeenCalled()
})

test('errors arrive cut to a readable length, and what is no news is left alone', () => {
  const onNews = vi.fn()
  const page = show({ html: '<p>', onNews })
  page.says({ problem: 'Uncaught ReferenceError: x is not defined' })
  page.says({ problem: 'x'.repeat(5000) })
  page.says({ blocked: 'https://cdn.example/a.js' })
  page.says({ problem: 7 })
  page.says(null)
  expect(onNews.mock.calls).toEqual([[{ problem: 'ReferenceError: x is not defined' }], [{ problem: 'x'.repeat(300) }], [{ blocked: 'https://cdn.example/a.js' }]])
})

test('allowed sites are named to the server, and the page starts over', () => {
  const page = show({ html: '<p>' })
  const before = page.frame()
  page.show({ html: '<p>', sites: ['cdn.example', 'fonts.example'] })
  expect(page.frame()).not.toBe(before)
  expect(page.frame().getAttribute('src')).toBe('/preview?site=cdn.example&site=fonts.example')
})
