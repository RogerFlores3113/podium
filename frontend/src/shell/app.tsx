import { useEffect } from 'react'
import { startShortcuts } from '../core/commands'
import { drawer, useNarrow } from '../core/layout'
import { useSlot } from '../core/registry'
import { Link, match, usePath } from '../core/router'
import { session } from '../core/session'
import { useStore } from '../core/store'
import { startTheme } from '../core/theme'
import { endToasts } from '../core/toasts'
import { Questions } from '../ui/dialog'
import { refuseStrayFiles } from '../ui/drop'
import { Guard } from '../ui/guard'
import { Nothing, Page, Problem } from '../ui/page'
import { Tips } from '../ui/tips'
import { Toasts } from '../ui/toasts'
import { Door } from './door'
import { Panel, useShownPanel } from './panel'
import { Sidebar, SidebarButton } from './sidebar'

export function App() {
  const now = useStore(session)
  if (now.phase === 'starting') return null
  return (
    <>
      {now.phase === 'in' ? <Window /> : <Door now={now} />}
      <Toasts />
      <Tips />
      <Questions />
    </>
  )
}

function Window() {
  const overlays = useSlot('overlay')
  const beside = useShownPanel()
  const isDrawn = useStore(drawer)
  const isCovered = useNarrow() && (isDrawn || beside !== null)
  useEffect(() => {
    const stop = [startShortcuts(), startTheme(), refuseStrayFiles()]
    window.addEventListener('pagehide', endToasts)
    return () => {
      window.removeEventListener('pagehide', endToasts)
      stop.forEach(end => end())
    }
  }, [])
  return (
    <div className="app">
      <Sidebar />
      <main className="main" inert={isCovered}>
        <CurrentPage />
      </main>
      {beside && <Panel {...beside} />}
      {overlays.map(({ id, view: Overlay }) => (
        <Guard key={id}>
          <Overlay />
        </Guard>
      ))}
    </div>
  )
}

function CurrentPage() {
  const path = usePath()
  for (const { path: pattern, view: View } of useSlot('page')) {
    const params = match(pattern, path)
    // Not one key for each address: a new chat gets its own while someone is typing in it.
    if (params) {
      return (
        <Guard retry={path} fallback={<Broken />}>
          <View params={params} />
        </Guard>
      )
    }
  }
  return (
    <>
      <header className="bar">
        <SidebarButton />
      </header>
      <Page title="Not here">
        <Nothing action={<Link to="/">New chat</Link>}>There is nothing at this address.</Nothing>
      </Page>
    </>
  )
}

function Broken() {
  return (
    <div className="page-column">
      <Problem error="This page could not be shown." again={() => location.reload()} />
    </div>
  )
}
