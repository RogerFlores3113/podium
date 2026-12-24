import { isOn, modules } from '../../core/registry'
import { useMe } from '../../core/me'
import { useUi } from '../../core/settings'
import { useStore } from '../../core/store'
import { Switch } from '../../ui/fields'
import { Page, Row, Rows } from '../../ui/page'

export function ModulesPage() {
  const me = useMe()
  const [off, setOff] = useUi<string[]>('off', [])
  const all = useStore(modules).filter(module => !module.fixed && (module.works?.(me) ?? true))
  return (
    <Page title="Modules">
      <p className="section-note">What is off is gone: no button, no shortcut, and models do not hear of it.</p>
      <Rows label="Modules">
        {all.map(module => (
          <Row key={module.id} item title={module.name} note={module.about}>
            <Switch
              label={module.name}
              on={isOn(module)}
              onChange={on => setOff(on ? off.filter(id => id !== module.id) : [...off, module.id])}
            />
          </Row>
        ))}
      </Rows>
    </Page>
  )
}
