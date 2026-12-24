import type { Module } from '../../core/module'
import { canStop, readAloud, stopReading } from './reading'
import { VoiceSettings } from './settings'

export const voiceModule: Module = {
  id: 'voice',
  name: 'Voice',
  about: 'Reads replies aloud with the voices of your computer. Nothing leaves it.',
  works: () => 'speechSynthesis' in globalThis,
  start: () => stopReading,
  fills: {
    messageAction: [{ id: 'read', name: 'Read aloud', on: 'reply', order: 40, run: message => void readAloud(message) }],
    command: [{ id: 'stopReading', name: 'Stop reading aloud', keys: 'escape', hidden: true, when: canStop, run: stopReading }],
    settingsPart: [{ id: 'voice', page: 'general', order: 50, view: VoiceSettings }],
  },
}
