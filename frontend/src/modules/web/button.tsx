import { useData } from '../../api/data'
import { keyOf, useOffers } from '../../chat/models'
import type { Composer } from '../../core/module'
import { useSettings } from '../../core/settings'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'

/** One switch for searching and for reading pages. What it shows is what happens, so it is off where no model could do either. */
export function WebButton({ composer }: { composer: Composer }) {
  const wanted = useStore(composer.state, now => now.options.web)
  const models = useStore(composer.state, now => now.models)
  const { offers } = useOffers()
  const chosen = useSettings(settings => settings.search_engine)
  const byProvider = chosen === 'auto' || chosen === 'provider'
  const { data: engines } = useData('GET /search-engines', byProvider ? null : {})
  const missing = engines?.find(({ id, ready }) => id === chosen && !ready)
  // Of several models, those that can will search, whatever the others can.
  const infos = models.map(({ model }) => offers.find(({ key }) => key === keyOf(model))?.info)
  const searchesItself = byProvider && infos.some(info => info?.web_search)
  const canUseIt = !infos.length || searchesItself || infos.some(info => info?.tools !== false)
  let label = 'Search the web'
  if (!canUseIt) label = 'This model cannot search the web'
  else if (missing) label = `Read web pages. ${missing.name} is not set up, so nothing is searched.`
  else if (chosen === 'provider' && infos.some(info => info) && !searchesItself) label = 'Read web pages. This model cannot search.'
  return <IconButton icon="web" label={label} aria-pressed={wanted && canUseIt} disabled={!canUseIt} onClick={() => composer.set({ web: !wanted })} />
}
