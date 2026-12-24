import { useSlot } from '../../core/registry'
import { Guard } from '../../ui/guard'

/** What other modules add to this page. */
export function SettingsParts({ of }: { of: string }) {
  return useSlot('settingsPart')
    .filter(part => part.page === of)
    .map(part => (
      <Guard key={part.id}>
        <part.view />
      </Guard>
    ))
}
