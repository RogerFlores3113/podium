import { useState } from 'react'
import { call, sentence } from '../../api/client'
import type { ServerChanges } from '../../api/schema'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { changesIn, linesFor } from './pairs'
import { changeServer, commandLine, type Server } from './servers'

/** Another command or address, and other variables or headers. */
export function EditServer({ server, onClose }: { server: Server; onClose(): void }) {
  const { command, args, url, env_names, header_names, to_confirm } = server
  const isProgram = command !== null
  const [names, sign] = isProgram ? ([env_names, '='] as const) : ([header_names, ':'] as const)
  const before = isProgram ? commandLine(command, args) : url!
  const [target, setTarget] = useState(before)
  const [folder, setFolder] = useState(server.cwd ?? '')
  const [lines, setLines] = useState(linesFor(names, sign))
  const [problem, setProblem] = useState<{ in: 'target' | 'lines'; text: string } | null>(null)
  const [isBusy, setBusy] = useState(false)

  const save = async () => {
    const pairs = changesIn(lines, sign, names)
    if (!pairs) return setProblem({ in: 'lines', text: `Write one per line, with ${isProgram ? 'an equals sign' : 'a colon'} after the name.` })
    setBusy(true)
    const moved = target.trim() === before ? {} : await whatIsMeant(target, isProgram)
    if (typeof moved === 'string') setProblem({ in: 'target', text: moved })
    else if (await changeServer(server, isProgram ? { ...moved, cwd: folder.trim() || null, env: { ...pairs, ...moved.env }, confirmed: to_confirm } : { ...moved, headers: { ...pairs, ...moved.headers } })) return onClose()
    setBusy(false)
  }

  return (
    <Dialog title={server.name} onClose={onClose} wide>
      <form
        className="form"
        onSubmit={event => {
          event.preventDefault()
          if (target.trim()) void save()
        }}
      >
        <TextField
          label={isProgram ? 'Program on this computer' : 'Address'}
          code
          autoFocus
          lines={isProgram ? 2 : undefined}
          value={target}
          onChange={setTarget}
          problem={problem?.in === 'target' ? problem.text : undefined}
        />
        <TextField
          label={isProgram ? 'Variables' : 'Headers'}
          code
          lines={Math.max(2, names.length + 1)}
          placeholder={isProgram ? 'API_KEY=…' : 'Authorization: Bearer …'}
          value={lines}
          onChange={setLines}
          hint="One per line. Dots stand for a value that is saved."
          problem={problem?.in === 'lines' ? problem.text : undefined}
        />
        {isProgram && <TextField label="Folder it starts in" code placeholder="Your home folder" value={folder} onChange={setFolder} />}
        <div className="dialog-actions">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary" disabled={!target.trim()} busy={isBusy}>
            {isProgram ? 'Save and start' : 'Save'}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

/** The command or address that was typed, or what is wrong with it. A program stays a program. */
async function whatIsMeant(text: string, isProgram: boolean): Promise<ServerChanges | string> {
  try {
    const { command, args, env, url, headers } = (await call('POST /mcp/servers/read', { body: { text } }))[0]!
    if (isProgram) return command ? { command, args, env } : 'This is not a command. To use an address, add another server.'
    return url ? { url, headers } : 'This is not an address. To use a program, add another server.'
  } catch (error) {
    return sentence(error)
  }
}
