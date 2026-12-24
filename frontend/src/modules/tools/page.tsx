import { useState } from 'react'
import { useData } from '../../api/data'
import { useStaying } from '../../core/leaving'
import { useMe } from '../../core/me'
import { takenAway, useSlot } from '../../core/registry'
import { Link, navigate } from '../../core/router'
import { changeSettings, useSettings } from '../../core/settings'
import { Button } from '../../ui/button'
import { Select, Switch } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { AddServer } from './add'
import { aboutServer, changeServer, removeServer, restart, RULES, signOut, useServers, type Rule, type Server } from './servers'
import { SignInButton } from './sign-in'

/** Settings, Tools: what models can use, and what each of it may do without asking. */
export function ToolsPage() {
  const parts = useSlot('settingsPart').filter(part => part.page === 'tools')
  const { guest } = useMe()
  const [isAdding, setAdding] = useState(false)
  return (
    <Page
      title="Tools"
      action={
        !guest && (
          <Button kind="primary" onClick={() => setAdding(true)}>
            Add server
          </Button>
        )
      }
    >
      <Servers />
      <BuiltIn />
      {parts.map(part => (
        <part.view key={part.id} />
      ))}
      {isAdding && <AddServer onClose={() => setAdding(false)} />}
    </Page>
  )
}

function Servers() {
  const { data, error, again } = useServers()
  const servers = useStaying(data)
  if (error && !servers) return <Problem error={error} again={again} />
  if (!servers) return null
  if (!servers.length) return <Nothing>No tool server yet. They let models work with more: your files, GitHub, a calendar.</Nothing>
  return (
    <Rows label="Tool servers">
      {servers.map(server => (
        <ServerRow key={server.id} server={server} />
      ))}
    </Rows>
  )
}

function ServerRow({ server }: { server: Server }) {
  const { id, name, state, enabled, signed_in } = server
  const page = `/settings/tools/${id}`
  const items = () => [
    { name: 'Restart', disabled: !enabled, run: () => void restart(server) },
    ...(signed_in ? [{ name: 'Sign out', run: () => void signOut(server) }] : []),
    'line' as const,
    { name: 'Remove', danger: true, run: () => removeServer(server) },
  ]
  return (
    <Row
      item
      title={
        <Link to={page} className="row-link">
          {name}
        </Link>
      }
      note={<span className={state === 'failed' ? 'bad' : undefined}>{aboutServer(server)}</span>}
    >
      {state === 'sign_in' && <SignInButton server={server} />}
      {state === 'needs_ok' && (
        <Button small onClick={() => navigate(page)}>
          Look at it
        </Button>
      )}
      <Switch label={`Use ${name}`} on={enabled} onChange={on => void changeServer(server, { enabled: on })} />
      <MenuButton label={`More for ${name}`} align="end" items={items} />
    </Row>
  )
}

/** Tools of Podium itself. Those of a module that is switched off are gone, so they are not listed. */
function BuiltIn() {
  const { data } = useData('GET /tools')
  const rules = useSettings(settings => settings.tool_rules)
  const gone = takenAway().off
  const tools = data?.filter(({ name }) => !gone.includes(name))
  if (!tools?.length) return null
  const choose = (name: string, rule: Rule) => void changeSettings({ tool_rules: { ...rules, [name]: rule } })
  return (
    <Section title="Built in">
      <Rows label="Built-in tools">
        {tools.map(({ name, title, description, usual, missing }) => (
          <Row key={name} item title={title} note={missing ?? description}>
            <Select<Rule> label={title} value={rules[name] ?? usual} options={RULES} onChange={rule => choose(name, rule)} />
          </Row>
        ))}
      </Rows>
    </Section>
  )
}
