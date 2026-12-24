import { useState } from 'react'
import { useData } from '../../api/data'
import type { ServerTool } from '../../api/schema'
import { useStaying } from '../../core/leaving'
import { Link, navigate } from '../../core/router'
import { Button } from '../../ui/button'
import { KeptField, Select, Switch, TextField } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { SettingsFrame } from '../settings/frame'
import { EditServer } from './edit'
import { SAVED } from './pairs'
import { changeServer, inFull, removeServer, restart, RULES, signOut, useServers, type Rule, type Server } from './servers'
import { ClientRow, SignInButton } from './sign-in'

const MANY = 12

/** Settings, Tools, one server. */
export function ServerPage({ params }: { params: Record<string, string> }) {
  const { data, error, again } = useServers()
  const server = useStaying(data)?.find(({ id }) => id === params.id)
  return (
    <SettingsFrame current="tools">
      {server ? (
        <Details key={server.id} server={server} />
      ) : (
        <Page title="Tools">
          {error && !data ? <Problem error={error} again={again} /> : data && <Nothing action={<Link to="/settings/tools">All tools</Link>}>This server is not there any more.</Nothing>}
        </Page>
      )}
    </SettingsFrame>
  )
}

function Details({ server }: { server: Server }) {
  const { name, command, enabled, env_names, header_names, signed_in, state } = server
  const [isEditing, setEditing] = useState(false)
  const values = command ? env_names : header_names
  return (
    <Page title={name} action={<Switch label={`Use ${name}`} on={enabled} onChange={on => void changeServer(server, { enabled: on })} />}>
      <Standing server={server} />
      <Rows>
        <Row title="Name" note="Models see it in front of each tool.">
          <KeptField label="Name" hideLabel value={name} onSave={value => value.trim() !== '' && changeServer(server, { name: value.trim() })} />
        </Row>
        <Row
          title={command ? 'Program on this computer' : 'Address'}
          note={
            <>
              <code className="as-written">{inFull(server, [])}</code>
              {values.length > 0 && <div>With {values.join(', ')}</div>}
            </>
          }
        >
          <Button small onClick={() => setEditing(true)}>
            Change
          </Button>
        </Row>
        {state === 'sign_in' && <ClientRow server={server} />}
        {signed_in && (
          <Row title="Account" note="You are signed in.">
            <Button small onClick={() => void signOut(server)}>
              Sign out
            </Button>
          </Row>
        )}
      </Rows>
      <Tools server={server} />
      <Log server={server} />
      <Section>
        <Button
          kind="danger"
          onClick={() => {
            navigate('/settings/tools', { replace: true })
            removeServer(server)
          }}
        >
          Remove {name}
        </Button>
      </Section>
      {isEditing && <EditServer server={server} onClose={() => setEditing(false)} />}
    </Page>
  )
}

/** What has to happen before it can be used. */
function Standing({ server }: { server: Server }) {
  const { state, message, env_names, to_confirm } = server
  if (state === 'starting') return <p className="muted small" role="status">Starting…</p>
  if (state === 'failed') return <Problem error={message ?? 'This server did not start.'} again={() => void restart(server)} />
  if (state === 'sign_in') return <Nothing action={<SignInButton server={server} isMain />}>{message}</Nothing>
  if (state !== 'needs_ok') return null
  return (
    <div className="card">
      <p>{message}</p>
      <pre className="command">{inFull(server, env_names.map(name => `${name}=${SAVED}`))}</pre>
      <p className="muted small">It runs on this computer and can do what you can do here. Start only what you trust.</p>
      <div className="dialog-actions">
        <Button kind="primary" onClick={() => void changeServer(server, { confirmed: to_confirm })}>
          Allow and start
        </Button>
      </div>
    </div>
  )
}

function Tools({ server }: { server: Server }) {
  const { tools, state } = server
  const [text, setText] = useState('')
  if (!tools.length) return state === 'ready' ? <Section title="Tools"><Nothing>This server has no tools.</Nothing></Section> : null
  const found = tools.filter(tool => `${tool.name} ${tool.title} ${tool.description}`.toLowerCase().includes(text.trim().toLowerCase()))
  const all = (rule: Rule, which: readonly ServerTool[] = found) => void changeServer(server, { rules: Object.fromEntries(which.map(({ name }) => [name, rule])) })
  const readers = found.filter(tool => tool.read_only)
  const items = () => [
    { name: 'Ask first for all of them', run: () => all('ask') },
    { name: 'Always allow those that only read', disabled: !readers.length, run: () => all('allow', readers) },
    { name: 'Always allow all of them', run: () => all('allow') },
    { name: 'Turn all of them off', run: () => all('off') },
  ]
  return (
    <Section title="Tools" action={<MenuButton label="All tools" align="end" items={items} />}>
      {tools.length > MANY && <TextField label="Search tools" hideLabel placeholder={`Search ${tools.length} tools`} value={text} onChange={setText} />}
      <Rows label="Tools">
        {found.map(tool => (
          <Row key={tool.name} item title={tool.title || tool.name} note={<About tool={tool} />}>
            <Select<Rule>
              label={tool.title || tool.name}
              value={tool.rule}
              options={RULES}
              onChange={rule => void changeServer(server, { rules: { [tool.name]: rule } })}
            />
          </Row>
        ))}
      </Rows>
      {!found.length && <Nothing>No tool with these words.</Nothing>}
    </Section>
  )
}

function About({ tool: { changed, description } }: { tool: ServerTool }) {
  return (
    <>
      {changed && <div className="news">This tool or its server changed since you allowed it, so Podium asks again.</div>}
      <div className="cut-lines" title={description}>
        {description}
      </div>
    </>
  )
}

/** What the program itself wrote. Only asked for when someone looks. */
function Log({ server }: { server: Server }) {
  const [isOpen, setOpen] = useState(false)
  const { data, again } = useData('GET /mcp/servers/{server_id}/log', isOpen ? { server_id: server.id } : null)
  return (
    <Section
      title="Log"
      action={
        <Button small onClick={() => (isOpen ? again() : setOpen(true))}>
          {isOpen ? 'Look again' : 'Show'}
        </Button>
      }
    >
      {isOpen && data && (data.lines.length ? <pre className="log">{data.lines.join('\n')}</pre> : <Nothing>The server has not said anything.</Nothing>)}
    </Section>
  )
}
