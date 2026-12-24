import type { ReactNode } from 'react'
import { useSlot } from '../../core/registry'
import { Link } from '../../core/router'
import { SidebarButton } from '../../shell/sidebar'

/** The list of all settings pages, and one of them beside it. */
export function SettingsFrame({ current, children }: { current: string; children: ReactNode }) {
  const pages = useSlot('settingsPage')
  return (
    <div className="settings">
      <header className="bar">
        <SidebarButton />
      </header>
      <div className="settings-body">
        <nav className="settings-index" aria-label="Settings">
          {pages.map(page => (
            <Link key={page.id} to={`/settings/${page.id}`} aria-current={page.id === current ? 'page' : undefined}>
              {page.name}
            </Link>
          ))}
        </nav>
        {children}
      </div>
    </div>
  )
}
