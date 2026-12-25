import { useEffect, useState } from 'react'
import { useStore } from '../../core/store'
import { Select } from '../../ui/fields'
import { Row } from '../../ui/page'
import { chosenVoice, localVoices } from './reading'

/** Only worth a line when there is something to choose from. */
export function VoiceSettings() {
  const chosen = useStore(chosenVoice)
  const [names, setNames] = useState<string[]>([])
  useEffect(() => {
    let isOver = false
    void localVoices().then(voices => isOver || setNames([...new Set(voices.map(voice => voice.name))]))
    return () => {
      isOver = true
    }
  }, [])
  if (names.length < 2) return null
  return (
    <Row title="Voice for reading aloud" note="Used for replies in its language. Others are read by a voice that speaks theirs.">
      <Select
        label="Voice for reading aloud"
        value={names.includes(chosen) ? chosen : ''}
        options={[{ value: '', name: 'The usual one' }, ...names.map(name => ({ value: name, name }))]}
        onChange={name => chosenVoice.set(name)}
      />
    </Row>
  )
}
