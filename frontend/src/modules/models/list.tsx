import { useEffect, useEffectEvent, useMemo, useState, type ReactNode } from 'react'
import { nameOf, type Offer } from '../../chat/models'
import { useUi } from '../../core/settings'
import { Floating } from '../../ui/floating'
import { Icon } from '../../ui/icon'
import { useList } from '../../ui/list'
import type { Side } from '../../ui/place'
import { facts, groupsFor } from './groups'

interface ModelListProps extends Side {
  label: string
  offers: Offer[]
  /** The keys of what is chosen now. */
  chosen: readonly string[]
  several?: boolean
  /** What else to say about a model in its line. */
  noteOf?(offer: Offer): string
  anchor: HTMLElement
  onChoose(offer: Offer): void
  onClose(): void
  /** What stands under the list. */
  children?: ReactNode
}

/** All models with a search field above them. The arrow keys work while the field has the focus. */
export function ModelList({ label, offers, chosen, several = false, noteOf, anchor, onChoose, onClose, children, ...where }: ModelListProps) {
  const [text, setText] = useState('')
  const [favourites, setFavourites] = useUi<string[]>('favourites', [])
  const [hidden] = useUi<string[]>('hidden_models', [])
  const [first] = useState(chosen) // what was chosen at the start stays in the list, so nothing moves while it is open
  // Found lines are others than those before: the mark goes to the best match, not to where it was.
  const idOf = (group: number, offer: Offer) => `${text.trim() ? 'found' : group}/${offer.key}`
  const groups = useMemo(() => groupsFor(offers, { text, favourites, hidden, chosen: first }), [offers, text, favourites, hidden, first])
  const lines = groups.flatMap((group, index) => group.offers.map(offer => ({ id: idOf(index, offer), offer })))
  const list = useList(lines, line => onChoose(line.offer))
  const beginAtChosen = useEffectEvent(() => {
    const line = lines.find(({ offer }) => chosen.includes(offer.key))
    if (!line) return
    list.activate(line)
    document.getElementById(list.option(line).id)?.scrollIntoView?.({ block: 'nearest' })
  })
  useEffect(() => beginAtChosen(), [])
  const like = (key: string) => setFavourites(favourites.includes(key) ? favourites.filter(other => other !== key) : [...favourites, key])
  return (
    <Floating anchor={anchor} onClose={onClose} role="dialog" aria-label={label} className="models" {...where}>
      <input
        className="models-search"
        aria-label="Search models"
        placeholder="Search models"
        value={text}
        onChange={event => setText(event.target.value)}
        autoFocus // it opens because someone wants to choose
        {...list.input}
      />
      <div {...list.list} aria-label="Models" aria-multiselectable={several} className="models-list">
        {groups.map((group, index) => (
          <div key={index} role="group" aria-label={group.name || 'Found'}>
            {group.name && (
              <div className="menu-title" role="presentation">
                {group.name}
              </div>
            )}
            {group.offers.map(offer => (
              <Line
                key={offer.key}
                offer={offer}
                option={list.option(lines.find(({ id }) => id === idOf(index, offer))!)}
                isChosen={chosen.includes(offer.key)}
                isLiked={favourites.includes(offer.key)}
                note={noteOf?.(offer) || (text ? offer.connection.name : group.name === offer.connection.name ? facts(offer) : aboutFavourite(offer, offers))}
                onLike={() => like(offer.key)}
              />
            ))}
            {group.more > 0 && <div className="menu-title">{group.more} more. Search to find them.</div>}
          </div>
        ))}
        {!groups.length && <div className="menu-title">{offers.length ? 'No model is called that.' : 'No models yet.'}</div>}
      </div>
      {children}
    </Floating>
  )
}

/** Favourites of all connections stand together, so those with the same name need to say where they are from. */
function aboutFavourite(offer: Offer, offers: Offer[]): string {
  const isTwice = offers.some(other => other !== offer && nameOf(other.info) === nameOf(offer.info))
  return [isTwice && offer.connection.name, facts(offer)].filter(Boolean).join(' · ')
}

function Line({ offer, option, isChosen, isLiked, note, onLike }: {
  offer: Offer
  option: React.HTMLAttributes<HTMLDivElement>
  isChosen: boolean
  isLiked: boolean
  note: string
  onLike(): void
}) {
  const label = isLiked ? 'Remove from favourites' : 'Add to favourites'
  return (
    <div className="menu-item" {...option}>
      <span className="tick" style={{ visibility: isChosen ? 'visible' : 'hidden' }}>
        <Icon name="check" size={15} />
      </span>
      <span className="grow cut">{nameOf(offer.info)}</span>
      <span className="note cut">{note}</span>
      <button
        type="button"
        tabIndex={-1}
        className={isLiked ? 'star on' : 'star'}
        aria-label={label}
        data-tip={label}
        onClick={event => {
          event.stopPropagation()
          onLike()
        }}
      >
        <Icon name="star" size={14} />
      </button>
    </div>
  )
}
