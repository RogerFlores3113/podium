import { keyOf, useOffers } from '../../chat/models'
import type { Composer } from '../../core/module'
import { useSettings } from '../../core/settings'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'

/** One switch. What it shows is what happens, so it is off where no model could search anyway. */
export function WebButton({ composer }: { composer: Composer }) {
  const wanted = useStore(composer.state, now => now.options.web)
  const models = useStore(composer.state, now => now.models)
  const { offers } = useOffers()
  const engine = useSettings(settings => settings.search_engine)
  const byProvider = engine === 'auto' || engine === 'provider'
  // Of several models, those that can will search, whatever the others can.
  const canSearch = !models.length || models.some(({ model }) => {
    const info = offers.find(({ key }) => key === keyOf(model))?.info
    return info?.tools !== false || (info.web_search && byProvider)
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
