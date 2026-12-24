import { command, run } from '../core/commands'
import { drawer, sidebar, toggleSidebar, useNarrow } from '../core/layout'
import { useSlot } from '../core/registry'
import { Link, usePath } from '../core/router'
import { useStore } from '../core/store'
import { IconButton, Keys } from '../ui/button'
import { Guard } from '../ui/guard'

export function Sidebar() {
  const isOpen = useStore(sidebar)
  const isDrawn = useStore(drawer)
  const path = usePath()
  const rows = useSlot('sidebarRow')
  const parts = useSlot('sidebarPart')
  const narrow = useNarrow()
  if (narrow ? !isDrawn : !isOpen) return null
  return (
    <>
      {narrow && <button type="button" className="side-veil" aria-label="Close the sidebar" onClick={() => drawer.set(false)} />}
      <nav className="side" aria-label="Podium">
        <div className="side-head">
          <Link to="/" className="brand">
            Podium
          </Link>
          <IconButton icon="sidebar" label="Hide sidebar" command="sidebar" />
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
    </>
  )
}

/** At the left end of the bar over a page, while the sidebar is not there. */
export function SidebarButton() {
  const isOpen = useStore(sidebar)
  const narrow = useNarrow()
  if (isOpen && !narrow) return null
  return <IconButton icon="sidebar" label="Show sidebar" command="sidebar" onClick={toggleSidebar} />
}
