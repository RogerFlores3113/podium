import { nameOf, type Offer } from '../../chat/models'
import { bytes, short } from '../../core/format'

export interface Group {
  name: string
  offers: Offer[]
  /** How many are left out, because nobody reads a list of hundreds. */
  more: number
}

const PER_GROUP = 12
const FOUND = 60

/** Letters in the same order, with anything between them: "snt5" finds "Sonnet 5". Lower is better, null is no match. */
export function distance(text: string, wanted: string): number | null {
  const all = text.toLowerCase()
  let at = -1
  let gaps = 0
  for (const letter of wanted.toLowerCase().replace(/\s+/g, '')) {
    const next = all.indexOf(letter, at + 1)
    if (next < 0) return null
    if (at >= 0) gaps += next - at - 1
    else gaps += next / 4 // a match further back is worth a little less
    at = next
  }
  return gaps
}

/** Favourites first, then one group for each connection. With a search text, the best matches. */
export function groupsFor(offers: Offer[], { text = '', favourites = [], hidden = [], chosen = [] }: {
  text?: string
  favourites?: readonly string[]
  hidden?: readonly string[]
  chosen?: readonly string[]
}): Group[] {
  if (text.trim()) {
    const found = offers
      .map(offer => ({ offer, far: distance(`${nameOf(offer.info)} ${offer.info.id} ${offer.connection.name}`, text) }))
      .filter((hit): hit is { offer: Offer; far: number } => hit.far !== null)
      .toSorted((a, b) => a.far - b.far)
      .map(hit => hit.offer)
    return found.length ? [{ name: '', offers: found.slice(0, FOUND), more: Math.max(0, found.length - FOUND) }] : []
  }
  const seen = offers.filter(offer => !hidden.includes(offer.key) || chosen.includes(offer.key))
  const liked = seen.filter(offer => favourites.includes(offer.key))
  const groups: Group[] = liked.length ? [{ name: 'Favourites', offers: liked, more: 0 }] : []
  for (const { connection } of seen) {
    if (groups.some(group => group.offers[0]!.connection === connection && group.name === connection.name)) continue
    const mine = seen.filter(offer => offer.connection === connection)
    const shown = mine.filter((offer, index) => index < PER_GROUP || chosen.includes(offer.key))
    groups.push({ name: connection.name, offers: shown, more: mine.length - shown.length })
  }
  return groups
}

/** "200k · $3 / $15" for providers, "4.7 GB" for models on this computer. */
export function facts({ info, connection }: Offer): string {
  const { context, price, size, loaded, note } = info
  const known = connection.local
    ? [loaded && 'loaded', size && bytes(size)]
    : [context && short(context), price && (price.input || price.output ? `$${price.input} / $${price.output}` : 'free')]
  return [...known, note].filter(Boolean).join(' · ')
}
