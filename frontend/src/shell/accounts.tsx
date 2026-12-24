// Accounts of hosted Podium. Clerk keeps them, and nothing of it is loaded anywhere else.
import { ClerkFailed, ClerkLoading, ClerkProvider, SignIn, useAuth, useClerk } from '@clerk/react'
import { useCallback, useEffect, useState } from 'react'
import { offline } from '../api/client'
import { signInWith } from '../core/session'
import { Button } from '../ui/button'
import { Problem } from '../ui/page'

const LOOK = {
  variables: {
    colorPrimary: 'var(--fill)',
    colorPrimaryForeground: 'var(--fill-text)',
    colorBackground: 'var(--surface)',
    colorForeground: 'var(--text)',
    colorMutedForeground: 'var(--muted)',
    colorInput: 'var(--surface)',
    colorInputForeground: 'var(--text)',
    colorBorder: 'var(--input-line)',
    colorNeutral: 'var(--text)',
    colorDanger: 'var(--bad)',
    fontFamily: 'var(--font)',
    borderRadius: 'var(--radius)',
  },
}

export function Accounts({ clerkKey }: { clerkKey: string }) {
  return (
    <ClerkProvider publishableKey={clerkKey} appearance={LOOK} signInFallbackRedirectUrl={location.pathname} afterSignOutUrl="/">
      <ClerkLoading>
        <p className="muted">Loading the sign-in…</p>
      </ClerkLoading>
      <ClerkFailed>
        <Problem error="The sign-in did not load. Check your connection, or switch off what blocks it." again={() => location.reload()} />
      </ClerkFailed>
      <Enter />
    </ClerkProvider>
  )
}

/** Goes in as soon as Clerk knows the person, which can be at once when they were here before. */
function Enter() {
  const { isSignedIn } = useAuth()
  const clerk = useClerk()
  const [problem, setProblem] = useState('')
  const enter = useCallback(() => {
    const token = async () => {
      try {
        return (await clerk.session?.getToken()) ?? null
      } catch {
        throw offline()
      }
    }
    void signInWith({ token, signOut: () => clerk.signOut() }).then(setProblem)
  }, [clerk])
  useEffect(() => {
    if (isSignedIn) enter()
  }, [isSignedIn, enter])
  if (!isSignedIn) return <SignIn routing="hash" />
  if (!problem) return null
  return (
    <Problem error={problem} again={enter}>
      <Button small onClick={() => void clerk.signOut()}>
        Use another account
      </Button>
    </Problem>
  )
}
