import { useLayoutEffect, useRef, type KeyboardEvent } from 'react'
import { command, run } from '../core/commands'
import { drawer, sidebar, toggleSidebar, useNarrow } from '../core/layout'
import { useSlot } from '../core/registry'
import { Link, usePath } from '../core/router'
import { useStore } from '../core/store'
import { IconButton, Keys } from '../ui/button'
import { useFocusAfter } from '../ui/focus'
import { Guard } from '../ui/guard'

const [SHOW, HIDE] = ['show-sidebar', 'hide-sidebar']
const toShow = () => document.getElementById(SHOW)?.focus()
const toHide = () => document.getElementById(HIDE)?.focus()

export function Sidebar() {
  const isOpen = useStore(sidebar)
  const isDrawn = useStore(drawer)
  const narrow = useNarrow()
  if (narrow) return isDrawn ? <Drawer /> : null
  return isOpen ? <Side /> : null
}

/** In a narrow window the sidebar covers the page, so it has the focus while it is there. */
function Drawer() {
  useLayoutEffect(toHide, [])
  const pressed = (event: KeyboardEvent) => {
    if (event.key !== 'Escape' || event.defaultPrevented) return
    event.preventDefault() // a reply that is being written goes on
    drawer.set(false)
  }
  return (
    <>
      {/* The keyboard has Esc, and the focus stays where it is. */}
      <button type="button" className="side-veil" aria-label="Close the sidebar" tabIndex={-1} onMouseDown={event => event.preventDefault()} onClick={() => drawer.set(false)} />
      <Side onKeyDown={pressed} />
    </>
  )
}

function Side({ onKeyDown }: { onKeyDown?(event: KeyboardEvent): void }) {
  const nav = useRef<HTMLElement>(null)
  const path = usePath()
  const rows = useSlot('sidebarRow')
  const parts = useSlot('sidebarPart')
  useFocusAfter(nav, toShow)
  return (
    // The keys come from the links and buttons inside of it.
    // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions
    <nav ref={nav} className="side" aria-label="Podium" onKeyDown={onKeyDown}>
      <div className="side-head">
        <Link to="/" className="brand">
          Podium
        </Link>
        <IconButton id={HIDE} icon="sidebar" label="Hide sidebar" command="sidebar" />
      </div>
      <div className="side-rows">
        {rows.map(row =>
          'to' in row ? (
            <Link key={row.id} to={row.to} className="side-row" aria-current={path.startsWith(row.to) ? 'page' : undefined}>
              <span className="cut">{row.name}</span>
            </Link>
          ) : (
            command(row.command) && (
              <button key={row.id} type="button" className="side-row" onClick={() => run(row.command)}>
                <span className="cut">{row.name}</span>
                <Keys of={row.command} />
              </button>
            )
          ),
        )}
      </div>
      <div className="side-scroll">
        {parts.map(part => (
          <Guard key={part.id}>
            <part.view />
          </Guard>
        ))}
      </div>
      <div className="side-foot">
        <Link to="/settings" className="side-row" aria-current={path.startsWith('/settings') ? 'page' : undefined}>
          <span className="cut">Settings</span>
          <Keys of="settings" />
        </Link>
      </div>
    </nav>
  )
}

/** At the left end of the bar over a page, while the sidebar is not there. */
export function SidebarButton() {
  const isOpen = useStore(sidebar)
  const narrow = useNarrow()
  return isOpen && !narrow ? null : <ShowSidebar />
}

function ShowSidebar() {
  const button = useRef<HTMLButtonElement>(null)
  useFocusAfter(button, toHide)
  return <IconButton ref={button} id={SHOW} icon="sidebar" label="Show sidebar" command="sidebar" onClick={toggleSidebar} />
}
