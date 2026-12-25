import { useData } from '../../api/data'
import { useMe } from '../../core/me'
import { isOn, modules } from '../../core/registry'
import { useUi } from '../../core/settings'
import { useStore } from '../../core/store'
import { CopyButton } from '../../ui/copy'
import { Switch } from '../../ui/fields'
import { Page, Problem, Row, Rows, Section } from '../../ui/page'
import { isOwn, ownId, problems } from './own'

const HOW = 'https://github.com/RogerFlores3113/podium/blob/main/docs/modules.md'

export function ModulesPage() {
  const me = useMe()
  const [off, setOff] = useUi<string[]>('off', [])
  const all = useStore(modules).filter(module => !module.fixed && !isOwn(module) && (module.works?.(me) ?? true))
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
      {me.abilities.modules && <OwnModules />}
    </Page>
  )
}

function OwnModules() {
  const { data, error, again } = useData('GET /modules')
  const [on, setOn] = useUi<string[]>('own', [])
  const loaded = useStore(modules)
  const wrong = useStore(problems)
  if (error) return <Problem error={error} again={again} />
  if (!data) return null
  const note = (
    <>
      A file in this folder adds something of your own. It can do in Podium whatever you can, so switch on only what you
      trust.{' '}
      <a href={HOW} target="_blank" rel="noreferrer">
        How to write one
      </a>
    </>
  )
  return (
    <Section title="Your own" note={note}>
      <Rows label="Your own modules">
        <Row item title="Folder" note={<code>{data.folder}</code>}>
          <CopyButton small label="Copy" text={() => data.folder} />
        </Row>
        {data.modules.map(({ name }) => {
          const module = loaded.find(({ id }) => id === ownId(name))
          const title = module?.name ?? `${name}.js`
          const problem = wrong.get(name)
          return (
            <Row key={name} item title={title} note={problem ? <span className="bad">{problem}</span> : module?.about}>
              <Switch label={title} on={on.includes(name)} onChange={wanted => setOn(wanted ? [...on, name] : on.filter(one => one !== name))} />
            </Row>
          )
        })}
      </Rows>
    </Section>
  )
}
