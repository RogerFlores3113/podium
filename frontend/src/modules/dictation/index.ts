import './dictation.css'
import { knownData } from '../../api/data'
import { current } from '../../chat/open'
import type { Module } from '../../core/module'
import { settings } from '../../core/settings'
import { DictateButton, DictationPart } from './button'
import { canDictate, dictate, running } from './running'

export const dictationModule: Module = {
  id: 'dictation',
  name: 'Dictation',
  about: 'Writes down what you say into the message box. The model that listens is chosen under Models.',
  works: () => 'mediaDevices' in navigator, // browsers hide the microphone from pages without https
  start() {
    // Nobody can say it all again, so the browser asks before it closes or loads the window.
    const asked = (event: BeforeUnloadEvent) => running.get().size && event.preventDefault()
    window.addEventListener('beforeunload', asked)
    return () => window.removeEventListener('beforeunload', asked)
  },
  fills: {
    composerButton: [{ id: 'dictate', side: 'right', order: 20, view: DictateButton }],
    composerPart: [{ id: 'dictation', order: 95, view: DictationPart }],
    command: [
      {
        id: 'dictate',
        name: 'Dictate',
        when: () => current.get() !== null && canDictate(settings()?.transcription_model, knownData('GET /connections')),
        run: () => void dictate(current.get()!.composer),
      },
    ],
  },
}
