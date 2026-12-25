import { useState } from 'react'
import { call, sentence } from '../../api/client'
import { changed, useData } from '../../api/data'
import type { SecretOut } from '../../api/schema'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { Row } from '../../ui/page'

interface SecretProps {
  /** Its name for the server, for example "tavily". */
  name: string
  /** Whose it is, for example "Tavily". */
  of: string
  isAddress?: boolean
  /** The page where people get one. */
  page?: string | null
}

/** A key that a tool needs, or the address of a server of one's own. Once it is saved, nobody can read it here again. */
export function SecretRow(props: SecretProps) {
  const { name, of, isAddress = false } = props
  const { data: secrets } = useData('GET /secrets')
  const [isOpen, setOpen] = useState(false)
  if (!secrets) return null
  const secret = secrets.find(one => one.name === name)
  const title = titleOf(of, isAddress)
  const verb = secret ? 'Change' : 'Add'
  return (
    <Row title={title} note={secret ? aboutSecret(secret) : 'None yet'}>
      {secret?.from === 'saved' && (
        <Button small kind="quiet" aria-label={`Remove: ${title}`} onClick={() => void forget(name)}>
          Remove
        </Button>
      )}
      <Button small aria-label={`${verb}: ${title}`} onClick={() => setOpen(true)}>
        {verb}
      </Button>
      {isOpen && <SecretDialog {...props} onClose={() => setOpen(false)} />}
    </Row>
  )
}

const titleOf = (of: string, isAddress: boolean) => (isAddress ? `Address of your ${of}` : `Key for ${of}`)

function aboutSecret({ from, hint }: SecretOut): string {
  if (from === 'saved') return hint ? `Ends in ${hint}` : 'Saved'
  return hint ? `From the environment, ends in ${hint}` : 'This Podium brings its own'
}

function SecretDialog({ name, of, isAddress = false, page, onClose }: SecretProps & { onClose(): void }) {
  const [value, setValue] = useState('')
  const [problem, setProblem] = useState('')
  const [isBusy, setBusy] = useState(false)
  const save = async () => {
    setBusy(true)
    try {
      await call('PUT /secrets/{name}', { name, body: { value } })
      changed('/secrets', '/search-engines', '/tools')
      onClose()
    } catch (error) {
      setProblem(sentence(error))
      setBusy(false)
    }
  }
  return (
    <Dialog title={titleOf(of, isAddress)} onClose={onClose}>
      <form
        className="form"
        onSubmit={event => {
          event.preventDefault()
          if (value.trim()) void save()
        }}
      >
        <TextField
          label={isAddress ? 'Address' : 'API key'}
          type={isAddress ? 'text' : 'password'}
          code
          autoFocus
          placeholder={isAddress ? 'http://localhost:8080' : undefined}
          value={value}
          onChange={setValue}
          problem={problem}
          hint={page && <a href={page} target="_blank" rel="noreferrer">Get a key at {of}</a>}
        />
        <div className="dialog-actions">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary" disabled={!value.trim()} busy={isBusy}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

async function forget(name: string): Promise<void> {
  try {
    await call('DELETE /secrets/{name}', { name })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/secrets', '/search-engines', '/tools')
}
