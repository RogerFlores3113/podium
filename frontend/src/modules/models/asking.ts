// A provider is asked before anything is saved, and can say no.
import { useEffect, useRef, useState } from 'react'
import { ApiError, sentence } from '../../api/client'

/** The state of one form. `save` fails with the reason of the provider, unless it is told to save anyway. */
export function useAsking<Wanted extends object, Saved>(
  save: (wanted: Wanted & { save_anyway?: boolean }) => Promise<Saved>,
  onSaved: (saved: Saved) => void,
) {
  const [isBusy, setBusy] = useState(false)
  const [refused, setRefused] = useState<{ wanted: Wanted; error: unknown; isOld: boolean } | null>(null)
  const changes = useRef(0)
  const isOpen = useRef(true)
  useEffect(() => {
    isOpen.current = true
    return () => {
      isOpen.current = false
    }
  }, [])

  const begin = async (wanted: Wanted & { save_anyway?: boolean }) => {
    const before = changes.current
    setBusy(true)
    setRefused(null)
    try {
      const saved = await save(wanted)
      if (isOpen.current) onSaved(saved) // whoever closed the form meanwhile is somewhere else now
    } catch (error) {
      setRefused({ wanted, error, isOld: changes.current !== before })
    } finally {
      setBusy(false)
    }
  }
  const error = refused?.error
  return {
    isBusy,
    begin,
    /** For every change in the form: what was refused is not what stands there any more. */
    forget() {
      changes.current += 1
      setRefused(null)
    },
    problem: error ? (error instanceof ApiError ? error : sentence(error)) : null,
    // The provider said no. Anything else, such as a missing address, has to be put right first.
    canSaveAnyway: !refused?.isOld && error instanceof ApiError && error.status === 422 && !['invalid', 'key_needed'].includes(error.kind),
    saveAnyway: () => begin({ ...refused!.wanted, save_anyway: true }),
  }
}
