import './dictation.css'
import { current } from '../../chat/open'
import type { Module } from '../../core/module'
import { settings } from '../../core/settings'
import { DictateButton, DictationPart } from './button'
import { dictate } from './running'

export const dictationModule: Module = {
  id: 'dictation',
  name: 'Dictation',
  about: 'Writes down what you say into the message box. The model that listens is chosen under Models.',
  works: () => 'mediaDevices' in navigator, // browsers hide the microphone from pages without https
  fills: {
    composerButton: [{ id: 'dictate', side: 'right', order: 20, view: DictateButton }],
    composerPart: [{ id: 'dictation', order: 95, view: DictationPart }],
    command: [
      {
        id: 'dictate',
        name: 'Dictate',
        when: () => Boolean(settings()?.transcription_model && current.get()),
        run: () => void dictate(current.get()!.composer),
      },
    ],
  },
}
