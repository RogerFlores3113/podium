import { useState } from 'react'
import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import type { FoundServer, NewServer } from '../../api/schema'
import { navigate } from '../../core/router'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { filled, isReady } from './blanks'
import { inFull } from './servers'

/** Takes whatever the page of a server shows, and says exactly what it would do before anything is added. */
export function AddServer({ onClose }: { onClose(): void }) {
  const [text, setText] = useState('')
  const [found, setFound] = useState<FoundServer[] | null>(null)
  const [added, setAdded] = useState<readonly number[]>([])
  const [problem, setProblem] = useState('')
  const [isBusy, setBusy] = useState(false)

  const read = async () => {
    setBusy(true)
    setProblem('')
    try {
      setFound(await call('POST /mcp/servers/read', { body: { text } }))
    } catch (error) {
      setProblem(sentence(error))
    }
    setBusy(false)
  }

  const done = (at: number, id: string) => {
    changed('/mcp/servers')
    const now = [...added, at]
    setAdded(now)
    if (now.length < found!.length) return
    onClose()
    navigate(now.length === 1 ? `/settings/tools/${id}` : '/settings/tools')
  }

  if (found) {
    return (
      <Dialog title={found.length > 1 ? `${found.length} servers` : 'Add server'} onClose={onClose} wide>
        <div className="found">
          {found.map((server, at) => added.includes(at) ? null : <Found key={at} server={server} onAdded={id => done(at, id)} onBack={() => setFound(null)} />)}
        </div>
      </Dialog>
    )
  }
  return (
    <Dialog title="Add server" onClose={onClose} wide>
      <form
        className="form"
        onSubmit={event => {
          event.preventDefault()
          if (text.trim()) void read()
        }}
      >
        <TextField
          label="Paste what the server's page shows"
          lines={6}
          code
          autoFocus
          placeholder={'npx -y @modelcontextprotocol/server-everything'}
          value={text}
          onChange={next => {
            setText(next)
            setAdded([]) // places in the old text
          }}
          problem={problem}
          hint="A command, an address, or a piece of a config file. Nothing is started before you have seen it."
        />
        <div className="dialog-actions">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary" disabled={!text.trim()} busy={isBusy}>
            Continue
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

const SECRET = /key|token|secret|password|auth|credential/i

/** The values that stood in the text. They decide what a program does as much as its command. */
function givenBy({ env, headers, missing }: FoundServer): string[] {
  const isMissing = (key: string) => missing.some(blank => blank.key === key && (blank.field === 'env' || blank.field === 'headers'))
  const written = (values: Readonly<Record<string, string>>, sign: string) =>
    Object.entries(values)
      .filter(([key]) => !isMissing(key))
      .map(([key, value]) => `${key}${sign}${value}`)
  return [...written(env, '='), ...written(headers, ': ')]
}

function Found({ server, onAdded, onBack }: { server: FoundServer; onAdded(id: string): void; onBack(): void }) {
  const { command, missing, warning } = server
  const [name, setName] = useState(server.name)
  const [values, setValues] = useState(() => missing.map(() => ''))
  const [problem, setProblem] = useState('')
  const [isBusy, setBusy] = useState(false)
  const ready = name.trim() !== '' && isReady(server, values)

  const add = async () => {
    setBusy(true)
    setProblem('')
    try {
      const body: NewServer = { ...filled(server, values), name: name.trim(), confirmed: true }
      onAdded((await call('POST /mcp/servers', { body })).id)
    } catch (error) {
      setProblem(sentence(error))
      setBusy(false)
    }
  }

  return (
    <form
      className="form"
      onSubmit={event => {
        event.preventDefault()
        if (ready) void add()
      }}
    >
      <div>
        <p>{command ? 'This program will run on this computer, and can do what you can do here:' : 'Models will use the tools at this address:'}</p>
        <pre className="command">{inFull(server, givenBy(server))}</pre>
        {warning && <p className="bad small">{warning}</p>}
      </div>
      <TextField label="Name" value={name} onChange={setName} problem={problem} autoFocus={!missing.length} />
      {missing.map((blank, at) => (
        <TextField
          key={at}
          label={blank.name}
          code
          type={SECRET.test(blank.name) ? 'password' : 'text'}
          autoFocus={at === 0}
          value={values[at]!}
          onChange={value => setValues(now => now.map((one, index) => (index === at ? value : one)))}
        />
      ))}
      <div className="dialog-actions">
        <Button onClick={onBack}>Back</Button>
        <Button submit kind="primary" disabled={!ready} busy={isBusy}>
          {command ? 'Add and start' : 'Add'}
        </Button>
      </div>
    </form>
  )
}
