import { useEffect, useState } from 'react'
import type { ApiError } from '../../api/client'
import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import { Link, navigate } from '../../core/router'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { CopyButton } from '../../ui/copy'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { Nothing, Page, Problem, Row } from '../../ui/page'
import { SettingsFrame } from '../settings/frame'
import { signIn, type Server } from './servers'

/** Leaves for the service's own page. Services that must know Podium first ask for an ID they gave out themselves. */
export function SignInButton({ server, isMain }: { server: Server; isMain?: boolean }) {
  const [isBusy, setBusy] = useState(false)
  const [address, setAddress] = useState<string | null>(null)
  const begin = async () => {
    setBusy(true)
    const refused = await signIn(server)
    setBusy(false)
    if (refused?.kind === 'client_needed') setAddress(String(refused.extra.redirect_uri))
    else if (refused) toast(refused.message, { bad: true })
  }
  return (
    <>
      <Button small={!isMain} kind={isMain ? 'primary' : 'plain'} busy={isBusy} onClick={() => void begin()}>
        Sign in
      </Button>
      {address !== null && <ClientDialog server={server} address={address} onClose={() => setAddress(null)} />}
    </>
  )
}

/** Podium keeps the ID and sends it with every sign-in, so one with a typing error in it has to be replaced here. */
export function ClientRow({ server }: { server: Server }) {
  const [isOpen, setOpen] = useState(false)
  return (
    <Row title="Client ID" note="Only for services where you registered Podium as an app.">
      <Button small aria-label="Change: Client ID" onClick={() => setOpen(true)}>
        Change
      </Button>
      {isOpen && <ClientDialog server={server} onClose={() => setOpen(false)} />}
    </Row>
  )
}

function ClientDialog({ server, address, onClose }: { server: Server; address?: string; onClose(): void }) {
  const [id, setId] = useState('')
  const [secret, setSecret] = useState('')
  const [error, setError] = useState<ApiError | null>(null)
  const go = async () => {
    setError(null)
    setError(await signIn(server, { client_id: id.trim(), client_secret: secret.trim() || undefined }))
  }
  return (
    <Dialog title={`Sign in to ${server.name}`} onClose={onClose}>
      <form
        className="form"
        onSubmit={event => {
          event.preventDefault()
          if (id.trim()) void go()
        }}
      >
        {address && (
          <>
            <p>This service has to know Podium first. Register an app on its website, with this address to come back to:</p>
            <p className="copy-line">
              <code>{address}</code>
              <CopyButton small text={() => address} />
            </p>
          </>
        )}
        <TextField label="Client ID" code autoFocus value={id} onChange={setId} hint="The website shows it once the app is registered." />
        <TextField label="Client secret" type="password" code value={secret} onChange={setSecret} hint="Only if the website shows one." />
        {error && <Problem error={error} />}
        <div className="dialog-actions">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary" disabled={!id.trim()}>
            Sign in
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

/** Where a service sends the browser back to. Its answer is in the address. */
export function FinishSignIn() {
  const [problem, setProblem] = useState('')
  useEffect(() => {
    let isHere = true
    call('POST /mcp/sign-in/finish', { body: { address: location.href } }).then(
      ({ id, name }) => {
        if (!isHere) return
        changed('/mcp/servers')
        toast(`You are signed in to ${name}.`)
        navigate(`/settings/tools/${id}`, { replace: true })
      },
      error => isHere && setProblem(sentence(error)),
    )
    return () => {
      isHere = false
    }
  }, [])
  return (
    <SettingsFrame current="tools">
      <Page title="Signing in">
        {problem ? (
          <Problem error={problem}>
            <Link to="/settings/tools" className="button small">
              Back to the tools
            </Link>
          </Problem>
        ) : (
          <Nothing>One moment.</Nothing>
        )}
      </Page>
    </SettingsFrame>
  )
}
