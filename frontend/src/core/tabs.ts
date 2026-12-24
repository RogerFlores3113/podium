/** Podium open in several tabs: one tells the others what it changed. */
export type News = { changed: string[] } | { settings: true } | { chat: string } | { asked: string } | { signedOut: true } | { whoIsInFront: string } | { inFront: string }

const channel = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('podium')

export function tellTabs(news: News): void {
  channel?.postMessage(news)
}

export function onNews(listener: (news: News) => void): () => void {
  const heard = (event: MessageEvent<News>) => listener(event.data)
  channel?.addEventListener('message', heard)
  return () => channel?.removeEventListener('message', heard)
}
