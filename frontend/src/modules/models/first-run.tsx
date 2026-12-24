import { useMe } from '../../core/settings'
import { Connect, openWhenEmpty } from './connect'

/** In place of a chat, as long as there is no model to talk to. */
export function FirstRun() {
  const { connections: canConnect } = useMe().abilities
  return (
    <div className="first-run">
      <h1>Connect a model</h1>
      {canConnect ? <Connect onDone={openWhenEmpty} /> : <p className="muted">There is no model to talk to right now. Sign in to an account to connect your own.</p>}
    </div>
  )
}
