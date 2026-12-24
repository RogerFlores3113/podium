import { useState } from 'react'
import { ApiError, sentence } from '../../api/client'
import type { Connection } from '../../api/types'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { Problem } from '../../ui/page'
import { changeConnection } from './connections'

/** Another address, another key, or both. They are tried out before they replace the old ones. */
export function AccessDialog({ connection, onClose }: { connection: Connection; onClose(): void }) {
  const [address, setAddress] = useState(connection.base_url)
  const [key, setKey] = useState('')
  const [isBusy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const isMoved = address.trim() !== connection.base_url
  const ready = address.trim() && (isMoved || key.trim())
  const save = async (save_anyway = false) => {
    setBusy(true)
    setError(null)
    try {
      await changeConnection(connection.id, { ...(isMoved && { base_url: address }), ...(key.trim() && { key }), save_anyway })
      toast('Saved.')
      onClose()
    } catch (problem) {
      setError(problem)
      setBusy(false)
    }
  }
  const isRefused = error instanceof ApiError && error.status === 422 && !['invalid', 'key_needed'].includes(error.kind)
  return (
    <Dialog title={connection.name} onClose={onClose}>
      <form
        className="connect-form"
        onSubmit={event => {
          event.preventDefault()
          if (ready) void save()
        }}
      >
        <TextField label="API key" type="password" code placeholder={placeholderFor(connection)} value={key} onChange={setKey} autoFocus />
        <TextField label="Address" code value={address} onChange={setAddress} hint={isMoved && connection.has_key ? 'A new address needs the key again.' : undefined} />
        {error !== null && (
          <Problem error={error instanceof ApiError ? error : sentence(error)}>
            {isRefused && (
              <Button small disabled={isBusy} onClick={() => void save(true)}>
                Save anyway
              </Button>
            )}
          </Problem>
        )}
        <div className="connect-end">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary" disabled={!ready} busy={isBusy}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

function placeholderFor({ has_key, key_env, key_hint }: Connection): string {
  if (key_env) return `Now read from ${key_env}`
  return has_key ? `The one that ends in ${key_hint}` : 'None'
}
