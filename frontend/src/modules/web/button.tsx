import { keyOf, useOffers } from '../../chat/models'
import type { Composer } from '../../core/module'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'

/** One switch. What it shows is what is sent, so it is off where the model could not search anyway. */
export function WebButton({ composer }: { composer: Composer }) {
  const wanted = useStore(composer.state, now => now.options.web)
  const models = useStore(composer.state, now => now.models)
  const { offers } = useOffers()
  const canSearch = models.every(({ model }) => {
    const info = offers.find(({ key }) => key === keyOf(model))?.info
    return info?.tools !== false || info.web_search
  })
  return (
    <IconButton
      icon="web"
      label={canSearch ? 'Search the web' : 'This model cannot search the web'}
      aria-pressed={wanted && canSearch}
      disabled={!canSearch}
      onClick={() => composer.set({ web: !wanted })}
    />
  )
}
