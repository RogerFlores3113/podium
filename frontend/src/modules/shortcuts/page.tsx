import { useEffect, useState, type KeyboardEvent } from 'react'
import { keysFor, type OwnKeys } from '../../core/commands'
import { keysOf, shown } from '../../core/keys'
import type { Command } from '../../core/module'
import { useSlot } from '../../core/registry'
import { useUi } from '../../core/settings'
import { Button } from '../../ui/button'
import { Page, Row, Rows, Section } from '../../ui/page'

/** Every command with its keys. A click on the keys, then the new ones. */
export function ShortcutsPage() {
  const commands = useSlot('command')
  const [own, setOwn] = useUi<OwnKeys>('keys', {})
  const [recording, setRecording] = useState<string | null>(null)
  const [problem, setProblem] = useState('')
  const [left, setLeft] = useState<{ line: string } | null>(null)
  // The button that was pressed is gone by then, and its line can be somewhere else.
  useEffect(() => {
    if (left) document.getElementById(buttonOf(left.line))?.focus()
  }, [left])
  const leave = (id: string) => {
    setRecording(null)
    setLeft({ line: id })
  }
  const change = (id: string, keys: string | null) => {
    leave(id)
    const others = Object.fromEntries(Object.entries(own).filter(([other]) => other !== id))
    setOwn(keys === null ? others : { ...others, [id]: keys })
  }
  const resetAll = () => {
    setOwn(null)
    if (commands[0]) leave(commands[0].id)
  }
  const line = (command: Command) => (
    <Row key={command.id} item title={command.name} note={noteFor(command, commands, own)}>
      {own[command.id] !== undefined && (
        <Button small kind="quiet" onClick={() => change(command.id, null)}>
          Reset
        </Button>
      )}
      {recording === command.id ? (
        <Recorder
          problem={problem}
          onProblem={setProblem}
          onBlur={() => setRecording(null)}
          onCancel={() => leave(command.id)}
          onRecord={keys => change(command.id, keys)}
        />
      ) : (
        <Button
          small
          id={buttonOf(command.id)}
          aria-label={`Keys for ${command.name}: ${keysFor(command).map(shown).join(' or ') || 'none'}`}
          onClick={() => {
            setProblem('')
            setRecording(command.id)
          }}
        >
          {keysFor(command).map(shown).join(' or ') || 'None'}
        </Button>
      )}
    </Row>
  )
  const [used, unused] = [commands.filter(command => keysFor(command).length), commands.filter(command => !keysFor(command).length)]
  return (
    <Page
      title="Shortcuts"
      action={Object.keys(own).length > 0 && <Button onClick={resetAll}>Reset all</Button>}
    >
      <Rows label="Shortcuts">{used.map(line)}</Rows>
      {unused.length > 0 && (
        <Section title="Without keys">
          <Rows label="Without keys">{unused.map(line)}</Rows>
        </Section>
      )}
    </Page>
  )
}

const buttonOf = (command: string) => `keys-${command}`

/** Two commands can share keys on purpose, such as Esc. It is worth a word only where the person made it so. */
function noteFor(command: Command, commands: Command[], own: OwnKeys) {
  const clash = commands.find(
    other => other.id !== command.id && (own[command.id] || own[other.id]) && keysFor(other).some(keys => keysFor(command).includes(keys)),
  )
  return clash && <span className="bad">The same keys as “{clash.name}”.</span>
}

function Recorder({ problem, onProblem, onRecord, onCancel, onBlur }: {
  problem: string
  onProblem(problem: string): void
  onRecord(keys: string): void
  onCancel(): void
  onBlur(): void
}) {
  const pressed = (event: KeyboardEvent) => {
    if (event.key === 'Tab') return
    event.preventDefault()
    event.stopPropagation()
    const keys = keysOf(event.nativeEvent)
    if (!keys) return
    if (keys === 'escape') return onCancel()
    if (keys === 'backspace' || keys === 'delete') return onRecord('')
    if (!/\b(mod|ctrl|alt)\+|^(shift\+)?f\d+$/.test(keys)) return onProblem(`Hold ${shown('mod')} or ${shown('alt')} as well, or it could not be typed any more.`)
    onRecord(keys)
  }
  return (
    <>
      {problem && <span className="bad small">{problem}</span>}
      <Button small autoFocus kind="primary" onKeyDown={pressed} onBlur={onBlur} onClick={onCancel} data-tip="Esc keeps the old ones, Backspace takes them away">
        Press the keys
      </Button>
    </>
  )
}
