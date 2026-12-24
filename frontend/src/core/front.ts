// Whether somebody is looking at Podium, in this window or in another one.
import { newId } from './ids'
import { onNews, tellTabs } from './tabs'

const ANSWER_MS = 250

export const isInFront = (): boolean => !document.hidden && document.hasFocus()

/** Asks the other windows, and waits a moment for their answer. */
export function isAnotherInFront(): Promise<boolean> {
  const question = newId()
  return new Promise(resolve => {
    const end = (answer: boolean) => {
      stop()
      clearTimeout(timer)
      resolve(answer)
    }
    const stop = onNews(news => 'inFront' in news && news.inFront === question && end(true))
    const timer = setTimeout(() => end(false), ANSWER_MS)
    tellTabs({ whoIsInFront: question })
  })
}

onNews(news => 'whoIsInFront' in news && isInFront() && tellTabs({ inFront: news.whoIsInFront }))
