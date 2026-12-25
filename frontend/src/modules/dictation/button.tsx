import { useData } from '../../api/data'
import type { Composer } from '../../core/module'
import { useSettings } from '../../core/settings'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'
import { canDictate, dictate, running, written } from './running'

export function DictateButton({ composer }: { composer: Composer }) {
  const model = useSettings(settings => settings.transcription_model)
  const { data: connections } = useData('GET /connections')
  const isRunning = useStore(running, now => now.has(composer))
  if (!canDictate(model, connections)) return null
  return <IconButton icon="mic" label="Dictate" aria-pressed={isRunning} onClick={() => void dictate(composer)} />
}

export function DictationPart({ composer }: { composer: Composer }) {
  const dictation = useStore(running, now => now.get(composer))
  const isWritten = useStore(written, now => now === composer)
  return (
    <>
      {dictation && <dictation.Line dictation={dictation} />}
      {/* The line is gone by then, and who cannot see the words has to hear that they are there. */}
      <p className="unseen" role="status">
        {isWritten && 'Written down'}
      </p>
    </>
  )
}
