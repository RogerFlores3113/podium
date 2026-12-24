import { useState, type FormEvent, type ReactNode } from 'react'
import { ApiError, sentence } from '../../api/client'
import { useData } from '../../api/data'
import type { NewConnection } from '../../api/schema'
import type { Connection, Preset } from '../../api/types'
import { many } from '../../core/format'
import { navigate } from '../../core/router'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { SelectField, TextField } from '../../ui/fields'
import { Problem, Row, Rows } from '../../ui/page'
import { connect, presetForKey } from './connections'

export const PROTOCOLS = [
  { value: 'openai-chat', name: 'OpenAI Chat Completions (most servers)' },
  { value: 'openai-responses', name: 'OpenAI Responses' },
  { value: 'anthropic', name: 'Anthropic Messages' },
  { value: 'gemini', name: 'Gemini' },
  { value: 'ollama', name: 'Ollama' },
] as const

/** The one provider that is always there, for addresses nobody has heard of. */
const ANY = 'custom'

/** Every way to a model: what this computer has, a key, or an address. */
export function Connect({ onDone, focus = false }: { onDone(connection: Connection): void; focus?: boolean }) {
  const { data: presets = [] } = useData('GET /presets')
  const { data: found = [] } = useData('GET /connections/detect')
  const [byHand, setByHand] = useState<{ key: string } | null>(null)
  const task = useConnecting(onDone)
  const change = (next: typeof byHand) => {
    task.forget()
    setByHand(next)
  }
  return (
    <div className="connect" onChange={task.forget}>
      {found.length > 0 && (
        <Rows label="Found on this computer">
          {found.map(({ preset, name, base_url, key_env, models }, index) => (
            <Row key={`${preset} ${base_url}`} item title={name} note={foundNote(key_env, models)}>
              <Button
                kind={index ? 'plain' : 'primary'}
                aria-label={`Use ${name}`}
                disabled={task.isBusy}
                onClick={() => void task.begin({ preset, base_url, key_env: key_env ?? undefined })}
              >
                Use
              </Button>
            </Row>
          ))}
        </Rows>
      )}
      {byHand ? (
        <ByHand presets={presets} isBusy={task.isBusy} given={byHand.key} onBack={() => change(null)} onSubmit={task.begin} />
      ) : (
        <ByKey presets={presets} isBusy={task.isBusy} focus={focus} isFirst={!found.length} onByHand={key => change({ key })} onSubmit={task.begin} />
      )}
      {task.problem && (
        <Problem error={task.problem}>
          {task.canSaveAnyway && (
            <Button small disabled={task.isBusy} onClick={() => void task.saveAnyway()}>
              Save anyway
            </Button>
          )}
        </Problem>
      )}
      {task.isBusy && (
        <p className="muted small" role="status">
          Asking for the list of models.
        </p>
      )}
    </div>
  )
}

function foundNote(key_env: string | null, models: number | null): string {
  if (key_env) return `Found a key in ${key_env}`
  return `Running on this computer${models === null ? '' : ` · ${many(models, 'model')}`}`
}

function useConnecting(onDone: (connection: Connection) => void) {
  const [isBusy, setBusy] = useState(false)
  const [refused, setRefused] = useState<{ wanted: NewConnection; error: unknown } | null>(null)
  const begin = async (wanted: NewConnection) => {
    setBusy(true)
    setRefused(null)
    try {
      const made = await connect(wanted)
      const count = made.models.filter(model => model.kind === 'chat').length
      toast(`${made.name} is connected${count ? ` with ${many(count, 'model')}` : ''}.`)
      onDone(made)
    } catch (error) {
      setRefused({ wanted, error })
    } finally {
      setBusy(false)
    }
  }
  const error = refused?.error
  return {
    isBusy,
    begin,
    /** What was refused is not what stands in the form any more. */
    forget: () => setRefused(null),
    problem: error ? (error instanceof ApiError ? error : sentence(error)) : null,
    // The provider said no. Anything else, such as a missing address, has to be put right first.
    canSaveAnyway: error instanceof ApiError && error.status === 422 && error.kind !== 'invalid',
    saveAnyway: () => begin({ ...refused!.wanted, save_anyway: true }),
  }
}

interface FormProps {
  presets: readonly Preset[]
  isBusy: boolean
  onSubmit(wanted: NewConnection): Promise<void>
}

const submitting = (run: () => void) => (event: FormEvent) => {
  event.preventDefault()
  run()
}

/** A key is enough. Most of them say by themselves where they belong. */
function ByKey({ presets, isBusy, onSubmit, focus, isFirst, onByHand }: FormProps & { focus: boolean; isFirst: boolean; onByHand(key: string): void }) {
  const [key, setKey] = useState('')
  const [chosen, setChosen] = useState('')
  const providers = presets.filter(preset => preset.key === 'needed' && preset.base_url)
  const known = presetForKey(providers, key)
  const preset = known ?? providers.find(({ id }) => id === chosen)
  const places = providers.filter(({ key_url }) => key_url).slice(0, 5)
  const elsewhere = (
    <p className="muted small">
      {!key.trim() && places.length > 0 && <>Get one from {listed(places.map(({ id, name, key_url }) => <a key={id} href={key_url} target="_blank" rel="noreferrer">{name}</a>))}. </>}
      Podium also works with{' '}
      <button type="button" className="link" onClick={() => onByHand(key.trim())}>
        any other address
      </button>
      .
    </p>
  )
  return (
    <form className="form" onSubmit={submitting(() => preset && void onSubmit({ preset: preset.id, key }))}>
      <TextField label="API key" hideLabel type="password" code placeholder="Paste an API key" value={key} onChange={setKey} autoFocus={focus} />
      {key.trim() && !known && (
        <SelectField
          label="Which provider is it from?"
          value={chosen}
          options={[{ value: '', name: 'Choose' }, ...providers.map(({ id, name }) => ({ value: id, name }))]}
          onChange={setChosen}
        />
      )}
      {!known && elsewhere}
      {key.trim() && (
        <div className="connect-end">
          <Button submit kind={isFirst ? 'primary' : 'plain'} disabled={!preset} busy={isBusy}>
            {preset ? `Connect to ${preset.name}` : 'Connect'}
          </Button>
        </div>
      )}
    </form>
  )
}

/** "a, b or c" */
function listed(items: ReactNode[]): ReactNode[] {
  return items.flatMap((item, index) => (index ? [index === items.length - 1 ? ' or ' : ', ', item] : [item]))
}

function ByHand({ presets, isBusy, onSubmit, given, onBack }: FormProps & { given: string; onBack(): void }) {
  const [id, setId] = useState(ANY)
  const [address, setAddress] = useState('')
  const [key, setKey] = useState(given)
  const [protocol, setProtocol] = useState<Connection['protocol']>('openai-chat')
  const preset = presets.find(one => one.id === id)
  const choose = (next: string) => {
    setId(next)
    setAddress(presets.find(one => one.id === next)?.base_url ?? '')
  }
  const ready = address.trim() && (preset?.key !== 'needed' || key.trim())
  const wanted = { preset: id, base_url: address, key: key || undefined, protocol: id === ANY ? protocol : undefined }
  const others = presets.filter(one => one.id !== ANY)
  return (
    <form className="form" onSubmit={submitting(() => ready && void onSubmit(wanted))}>
      <SelectField
        label="Provider"
        value={id}
        options={[{ value: ANY, name: 'Any address' }, ...others.map(one => ({ value: one.id, name: one.name }))]}
        onChange={choose}
      />
      <TextField
        label="Address"
        code
        placeholder={preset?.address_example || 'http://localhost:8000/v1'}
        value={address}
        onChange={setAddress}
        autoFocus
      />
      <TextField label={preset?.key === 'needed' ? 'API key' : 'API key, if it needs one'} type="password" code value={key} onChange={setKey} />
      {id === ANY && <SelectField<Connection['protocol']> label="Protocol" value={protocol} options={PROTOCOLS} onChange={value => setProtocol(value)} />}
      <div className="connect-end">
        <Button onClick={onBack}>Back</Button>
        <Button submit kind="primary" disabled={!ready} busy={isBusy}>
          Connect
        </Button>
      </div>
    </form>
  )
}

/** Where to go once it is connected: a server that does not list its models needs their names. */
export function openWhenEmpty({ id, models }: Connection): void {
  if (!models.some(model => model.kind === 'chat')) navigate(`/settings/models/${id}`)
}

export function ConnectDialog({ onClose }: { onClose(): void }) {
  return (
    <Dialog title="Add provider" onClose={onClose}>
      <Connect
        focus
        onDone={made => {
          onClose()
          openWhenEmpty(made)
        }}
      />
    </Dialog>
  )
}
