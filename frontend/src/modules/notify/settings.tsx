import { useStore } from '../../core/store'
import { toast } from '../../core/toasts'
import { Select } from '../../ui/fields'
import { Row } from '../../ui/page'
import { when, type When } from './tell'

export function NotifySettings() {
  const now = useStore(when)
  const isAllowed = Notification.permission === 'granted'
  return (
    <Row title="Tell me when a reply is done" note="Also when a tool asks to run. Each browser has its own choice.">
      <Select<When>
        label="Tell me when a reply is done"
        value={isAllowed ? now : 'never'}
        options={[
          { value: 'never', name: 'Never' },
          { value: 'away', name: 'While I am elsewhere' },
          { value: 'always', name: 'Always' },
        ]}
        onChange={value => void choose(value)}
      />
    </Row>
  )
}

async function choose(value: When): Promise<void> {
  if (value !== 'never' && (await Notification.requestPermission()) !== 'granted') {
    toast('Your browser does not let Podium notify you. Allow it in the settings of your browser, then choose again.', { bad: true })
    return
  }
  when.set(value)
}
