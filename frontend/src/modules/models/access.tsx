import { useState } from 'react'
import type { ConnectionChanges } from '../../api/schema'
import type { Connection } from '../../api/types'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { Problem } from '../../ui/page'
import { useAsking } from './asking'
import { changeConnection, headersIn, HEADERS_WRONG } from './connections'

/** Another address, another key, or both. They are tried out before they replace the old ones. */
export function AccessDialog({ connection, onClose }: { connection: Connection; onClose(): void }) {
  const [address, setAddress] = useState(connection.base_url)
  const [key, setKey] = useState('')
  const [lines, setLines] = useState('')
  const [isWrong, setWrong] = useState(false)
  const task = useAsking((changes: ConnectionChanges) => changeConnection(connection.id, changes), () => {
    toast('Saved.')
    onClose()
  })
  const isMoved = address.trim() !== connection.base_url
  const ready = address.trim() && (isMoved || key.trim())
  const needsHeaders = isMoved && connection.header_names.length > 0
  const problem = isWrong ? HEADERS_WRONG : task.problem
  const save = () => {
    const headers = needsHeaders && lines.trim() ? headersIn(lines) : undefined
    setWrong(headers === null)
    if (headers !== null) void task.begin({ ...(isMoved && { base_url: address }), ...(key.trim() && { key }), ...(headers && { headers }) })
  }
  return (
    <Dialog title={connection.name} onClose={onClose}>
      <form
        className="form"
        onChange={() => {
          setWrong(false)
          task.forget()
        }}
        onSubmit={event => {
          event.preventDefault()
          if (ready) save()
        }}
      >
        <TextField label="API key" type="password" code placeholder={placeholderFor(connection)} value={key} onChange={setKey} autoFocus />
        <TextField label="Address" code value={address} onChange={setAddress} hint={isMoved && connection.has_key ? 'A new address needs the key again.' : undefined} />
        {needsHeaders && (
          <TextField label="Headers" lines={2} code placeholder={connection.header_names.map(name => `${name}: …`).join('\n')} value={lines} onChange={setLines} hint="A new address needs them again. One per line." />
        )}
        {problem && (
          <Problem error={problem}>
            {task.canSaveAnyway && (
              <Button small disabled={task.isBusy} onClick={() => void task.saveAnyway()}>
                Save anyway
              </Button>
            )}
          </Problem>
        )}
        <div className="connect-end">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary" disabled={!ready} busy={task.isBusy}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

function placeholderFor({ has_key, key_env, key_hint }: Connection): string {
  if (key_env) return `Now read from ${key_env}`
  if (!has_key) return 'None'
  return key_hint ? `The one that ends in ${key_hint}` : 'Saved'
}
