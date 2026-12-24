import type { KeyboardEvent, PointerEvent, ReactNode } from 'react'
import { closePanel, panel, panelWidth } from '../core/layout'
import { useSlot } from '../core/registry'
import { useStore } from '../core/store'
import { IconButton } from '../ui/button'
import { Guard } from '../ui/guard'
import { Problem } from '../ui/page'

const [NARROWEST, WIDEST] = [320, 1000]
const TITLE = 'panel-title'
const within = (width: number) => Math.round(Math.max(NARROWEST, Math.min(WIDEST, width)))

/** What a module shows beside the chat, for example a page a model has written. */
export function Panel() {
  const shown = useStore(panel)
  const width = useStore(panelWidth)
  const fill = useSlot('panel').find(item => item.id === shown?.id)
  if (!shown || !fill) return null
  const drag = (event: PointerEvent<HTMLElement>) => {
    if (event.currentTarget.hasPointerCapture(event.pointerId)) panelWidth.set(within(innerWidth - event.clientX))
  }
  const press = (event: KeyboardEvent) => {
    const step = { ArrowLeft: 32, ArrowRight: -32 }[event.key]
    if (step) panelWidth.set(now => within(now + step))
  }
  return (
    <aside className="panel" style={{ width }} aria-labelledby={TITLE}>
      <div
        className="panel-edge"
        role="separator"
        // A line that can be moved is a control, with the keyboard too.
        // oxlint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        aria-label="Width"
        aria-orientation="vertical"
        aria-valuenow={width}
        aria-valuemin={NARROWEST}
        aria-valuemax={WIDEST}
        onPointerDown={event => event.currentTarget.setPointerCapture(event.pointerId)}
        onPointerMove={drag}
        onKeyDown={press}
      />
      <Guard retry={shown} fallback={<Problem error="This could not be shown." again={closePanel} />}>
        <fill.view value={shown.value} />
      </Guard>
    </aside>
  )
}

/** The bar of a panel: what it shows, what can be done with it, and the way out. */
export function PanelHead({ title, note, children }: { title: string; note?: string; children?: ReactNode }) {
  return (
    <header className="panel-head">
      <div className="grow">
        <h2 id={TITLE} className="cut">
          {title}
        </h2>
        {note && <p className="muted cut">{note}</p>}
      </div>
      {children}
      <IconButton icon="close" label="Close" command="closePanel" onClick={closePanel} />
    </header>
  )
}
