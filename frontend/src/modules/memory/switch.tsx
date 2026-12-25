import type { Composer } from '../../core/module'
import { useSettings } from '../../core/settings'
import { useStore } from '../../core/store'
import { Switch } from '../../ui/fields'
import { Row } from '../../ui/page'

/** For one chat. Not there while memory is off everywhere. */
export function MemorySwitch({ composer }: { composer: Composer }) {
  const isUsed = useSettings(settings => settings.memory)
  const on = useStore(composer.state, now => now.options.memory)
  if (!isUsed) return null
  return (
    <Row title="Memory">
      <Switch label="Memory" on={on} onChange={memory => composer.set({ memory })} />
    </Row>
  )
}
