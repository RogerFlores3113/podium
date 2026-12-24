import { act } from '@testing-library/react'
import type { PageNews } from '../ui/sandbox'

export const frameIn = (place: ParentNode): HTMLIFrameElement => place.querySelector('iframe')!

/** What a page in a sandbox reports about itself. */
export function fireNews(frame: HTMLIFrameElement, news: PageNews): void {
  act(() => void window.dispatchEvent(new MessageEvent('message', { data: news, source: frame.contentWindow })))
}
