import { useState } from 'react'
import { begin, signIn, signInAsGuest, type Session } from '../core/session'
import { Button } from '../ui/button'
import { TextField } from '../ui/fields'
import { Problem } from '../ui/page'

/** What stands there while nobody is signed in. */
export function Door({ now }: { now: Extract<Session, { phase: 'out' }> }) {
  const { welcome, problem } = now
  return (
    <main className="door">
      <h1>Podium</h1>
      {problem && <Problem error={problem} again={welcome ? undefined : () => void begin()} />}
      {welcome?.mode === 'local' && (welcome.takes_password ? <Password /> : <OpenAgain />)}
      {welcome?.mode === 'hosted' && <Hosted />}
    </main>
  )
}

function OpenAgain() {
  return (
    <p>
      Run <code>podium</code> in a terminal on this computer. It opens this page and signs you in.
    </p>
  )
}

function Password() {
  const [password, setPassword] = useState('')
  const [problem, setProblem] = useState('')
  const [busy, setBusy] = useState(false)
  const enter = async () => {
    setBusy(true)
    setProblem(await signIn({ password }))
    setBusy(false)
  }
  return (
    <form
      onSubmit={event => {
        event.preventDefault()
        void enter()
      }}
    >
      <TextField label="Password" type="password" value={password} onChange={setPassword} problem={problem} autoFocus />
      <Button kind="primary" submit busy={busy} disabled={!password}>
        Sign in
      </Button>
    </form>
  )
}

function Hosted() {
  const [problem, setProblem] = useState('')
  return (
    <>
      <Button onClick={async () => setProblem(await signInAsGuest())}>Try it as a guest</Button>
      {problem && <Problem error={problem} />}
    </>
  )
}
