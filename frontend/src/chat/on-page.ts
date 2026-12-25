import { useEffect } from 'react'
import type { LiveChat } from './live-chat'
import { closePanel } from '../core/layout'
import { useOffers } from './models'
import { current, seen } from './open'

/** What every page with a message box does for its chat: shortcuts mean this one, news arrive, and it has a model. */
export function useOnPage(chat: LiveChat) {
  const { offers, loading } = useOffers()
  useEffect(() => {
    current.set(chat)
    const leave = chat.attach()
    return () => {
      current.set(null)
      closePanel() // it shows something of this chat
      leave()
    }
  }, [chat])
  useEffect(() => chat.composer.settle(offers), [chat, offers])
  useEffect(() => {
    const look = () => document.hidden || seen(chat.id)
    look()
    document.addEventListener('visibilitychange', look)
    return () => document.removeEventListener('visibilitychange', look)
  }, [chat])
  return { offers, loading }
}
