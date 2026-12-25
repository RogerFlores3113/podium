import { useSlot } from '../../core/registry'
import { Guard } from '../../ui/guard'
import { Nothing, Page, Problem } from '../../ui/page'
import { SettingsFrame } from './frame'

/** Without a name in the address, the first page. */
export function SettingsPage({ params }: { params: Record<string, string> }) {
  const pages = useSlot('settingsPage')
  const page = params.id ? pages.find(({ id }) => id === params.id) : pages[0]
  return (
    <SettingsFrame current={page?.id ?? ''}>
      {page ? (
        <Guard key={page.id} fallback={<Problem error="These settings could not be shown." />}>
          <page.view />
        </Guard>
      ) : (
        <Page title="Settings">
          <Nothing>There are no settings with this name.</Nothing>
        </Page>
      )}
    </SettingsFrame>
  )
}
