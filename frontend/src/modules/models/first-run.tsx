import { useData } from '../../api/data'
import type { Connection } from '../../api/types'
import { useMe } from '../../core/me'
import { Link } from '../../core/router'
import { Switch } from '../../ui/fields'
import { Row, Rows } from '../../ui/page'
import { Connect, openWhenEmpty } from './connect'
import { changeAtOnce } from './connections'

/** In place of a chat, as long as there is no model to talk to. */
export function FirstRun() {
  const { connections: canConnect } = useMe().abilities
  return (
    <div className="first-run">
      <h1>Connect a model</h1>
      {canConnect ? (
        <>
          <Connected />
          <Connect onDone={openWhenEmpty} />
        </>
      ) : (
        <p className="muted">There is no model to talk to right now. Sign in to an account to connect your own.</p>
      )}
    </div>
  )
}

/** What is there already but has no model to offer, for example because it is switched off. */
function Connected() {
  const { data: connections = [] } = useData('GET /connections')
  if (!connections.length) return null
  return (
    <Rows label="Connected already">
      {connections.map(connection => (
        <Row key={connection.id} item title={<Link to={`/settings/models/${connection.id}`} className="row-link">{connection.name}</Link>} note={whyNone(connection)}>
          <Switch label={`Use ${connection.name}`} on={connection.enabled} onChange={enabled => void changeAtOnce(connection.id, { enabled })} />
        </Row>
      ))}
    </Rows>
  )
}

function whyNone({ enabled, last_error }: Connection): string {
  if (!enabled) return 'Off'
  return last_error?.message ?? 'No models yet'
}
