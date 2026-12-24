import { lazily } from '../../core/lazily'
import type { Composer } from '../../core/module'
import { useSettings } from '../../core/settings'
import { useStore } from '../../core/store'
import { IconButton } from '../../ui/button'
import { dictate, running } from './running'

const Line = lazily(() => import('./line').then(module => module.Line))

/** There is none without a model that listens. */
export function DictateButton({ composer }: { composer: Composer }) {
  const isReady = useSettings(settings => settings.transcription_model !== null)
  const isRunning = useStore(running, now => now.has(composer))
  if (!isReady) return null
  return <IconButton icon="mic" label="Dictate" aria-pressed={isRunning} onClick={() => void dictate(composer)} />
}

export function DictationPart({ composer }: { composer: Composer }) {
  const dictation = useStore(running, now => now.get(composer))
  return dictation ? <Line dictation={dictation} /> : null
}
