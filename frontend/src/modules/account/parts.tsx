import { useMe } from '../../core/me'
import { signOut } from '../../core/session'
import { Button } from '../../ui/button'
import { Row } from '../../ui/page'

export function AccountSettings() {
  const { guest, abilities } = useMe()
  const isLocal = abilities.mcp_programs
  const how = isLocal ? 'To come back, run podium open in a terminal, or use the password if there is one.' : undefined
  return (
    <Row title="Signed in here" note={guest ? 'As a guest. Chats of guests are kept for a day.' : how}>
      <Button small onClick={signOut}>
        Sign out
      </Button>
    </Row>
  )
}

/** Guests should know that it ends, and where to go on. */
export function GuestNote() {
  const { guest } = useMe()
  if (!guest) return null
  return (
    <p className="side-note">
      You are a guest. Your chats are kept for a day.{' '}
      <button type="button" className="link" onClick={signOut}>
        Sign in
      </button>{' '}
      to use your own models.
    </p>
  )
}
