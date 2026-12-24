import { useState } from 'react'
import { keyOf, nameOf, type Offer } from '../../chat/models'
import type { ModelRef } from '../../api/types'
import { Icon } from '../../ui/icon'
import { MenuButton } from '../../ui/menu'
import { ModelList } from './list'

/** Says which model is used for something, and lets it be changed or left to Podium. */
export function ModelField({ label, value, usual, offers, onChange }: {
  label: string
  value: ModelRef | null
  /** What happens without a choice, for example "The one used last". */
  usual: string
  offers: Offer[]
  onChange(value: ModelRef | null): void
}) {
  const [anchor, setAnchor] = useState<HTMLElement | null>(null)
  const chosen = value && offers.find(offer => offer.key === keyOf(value))
  return (
    <>
      <button type="button" className="button" aria-haspopup="dialog" aria-expanded={anchor !== null} aria-label={`${label}: ${chosen ? nameOf(chosen.info) : usual}`} onClick={event => setAnchor(anchor ? null : event.currentTarget)}>
        <span className="cut">{chosen ? nameOf(chosen.info) : usual}</span>
        <Icon name="down" size={14} />
      </button>
      {value && <MenuButton label={label} align="end" items={() => [{ name: usual, run: () => onChange(null) }]} />}
      {anchor && (
        <ModelList
          label={label}
          offers={offers}
          chosen={chosen ? [chosen.key] : []}
          anchor={anchor}
          align="end"
          onClose={() => setAnchor(null)}
          onChoose={offer => {
            onChange(offer.ref)
            setAnchor(null)
          }}
        />
      )}
    </>
  )
}
