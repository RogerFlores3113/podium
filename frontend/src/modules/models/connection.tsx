import { useState } from 'react'
import { ApiError } from '../../api/client'
import { useData } from '../../api/data'
import type { ConnectionChanges } from '../../api/schema'
import type { Connection, ModelInfo } from '../../api/types'
import { keyOf, nameOf } from '../../chat/models'
import { distance } from '../../core/find'
import { bytes, short } from '../../core/format'
import { Link, navigate } from '../../core/router'
import { useUi } from '../../core/settings'
import { toast } from '../../core/toasts'
import { Button, IconButton } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { KeptField, Select, Switch, TextField } from '../../ui/fields'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { SettingsFrame } from '../settings/frame'
import { AccessDialog } from './access'
import { PROTOCOLS } from './connect'
import { changeAtOnce, changeConnection, headersIn, HEADERS_WRONG, lookAgain, removeConnection } from './connections'

const SHOWN = 60

/** Settings, Models, one provider. */
export function ConnectionPage({ params }: { params: Record<string, string> }) {
  const { data, error, again } = useData('GET /connections')
  const connection = data?.find(({ id }) => id === params.id)
  return (
    <SettingsFrame current="models">
      {connection ? (
        <Details key={connection.id} connection={connection} />
      ) : (
        <Page title="Models">
          {error && !data ? <Problem error={error} again={again} /> : data && <Nothing action={<Link to="/settings/models">All providers</Link>}>This provider is not connected any more.</Nothing>}
        </Page>
      )}
    </SettingsFrame>
  )
}

function Details({ connection }: { connection: Connection }) {
  const { id, name, preset, protocol, base_url, enabled, has_key, key_env, header_names, last_error, options } = connection
  const [open, setOpen] = useState<'access' | 'headers' | null>(null)
  const isOwnAddress = preset === 'custom' || connection.local || header_names.length > 0
  return (
    <Page title={name} action={<Switch label={`Use ${name}`} on={enabled} onChange={on => void changeAtOnce(id, { enabled: on })} />}>
      {last_error && <Problem error={new ApiError(0, last_error.kind, last_error.message, last_error.detail)} again={() => void lookAgain(id)} />}
      <Rows>
        <Row title="Name">
          <KeptField label="Name" hideLabel value={name} onSave={value => value.trim() !== '' && changeAtOnce(id, { name: value.trim() })} />
        </Row>
        <Row title="API key" note={keyNote(connection)}>
          {isOwnAddress && (has_key || key_env) && (
            <Button small kind="quiet" aria-label="Remove the API key" onClick={() => void changeAccess(id, { key: null })}>
              Remove
            </Button>
          )}
          <Button small onClick={() => setOpen('access')}>
            Change
          </Button>
        </Row>
        <Row title="Address" note={base_url}>
          <Button small onClick={() => setOpen('access')}>
            Change
          </Button>
        </Row>
        {preset === 'custom' && (
          <Row title="Protocol">
            <Select<Connection['protocol']> label="Protocol" value={protocol} options={PROTOCOLS} onChange={value => void changeAccess(id, { protocol: value })} />
          </Row>
        )}
        {isOwnAddress && (
          <Row title="Headers" note={header_names.length ? header_names.join(', ') : 'None. Some servers want more than a key.'}>
            <Button small onClick={() => setOpen('headers')}>
              Change
            </Button>
          </Row>
        )}
        {protocol === 'ollama' && connection.local && (
          <Row title="Context" note="How much of a chat a model reads at once. More needs more memory.">
            <Select
              label="Context"
              value={String(options.num_ctx ?? '')}
              options={[{ value: '', name: 'Usual' }, ...CONTEXTS.map(size => ({ value: String(size), name: `${short(size)} tokens` }))]}
              onChange={value => void changeAtOnce(id, { options: withContext(options, value) })}
            />
          </Row>
        )}
      </Rows>
      <Models connection={connection} />
      <Section>
        <Button kind="danger" onClick={() => void removeConnection(connection).then(isGone => isGone && navigate('/settings/models', { replace: true }))}>
          Remove {name}
        </Button>
      </Section>
      {open === 'access' && <AccessDialog connection={connection} onClose={() => setOpen(null)} />}
      {open === 'headers' && <HeadersDialog connection={connection} onClose={() => setOpen(null)} />}
    </Page>
  )
}

const CONTEXTS = [8192, 16384, 32768, 65536, 131072, 262144]

function withContext(options: Connection['options'], value: string): Connection['options'] {
  if (value) return { ...options, num_ctx: Number(value) }
  return Object.fromEntries(Object.entries(options).filter(([name]) => name !== 'num_ctx'))
}

function keyNote({ has_key, key_env, key_hint }: Connection): string {
  if (key_env) return `Read from ${key_env} every time`
  if (!has_key) return 'None'
  return key_hint ? `Ends in ${key_hint}` : 'Saved'
}

async function changeAccess(id: string, changes: Pick<ConnectionChanges, 'key' | 'protocol'>): Promise<void> {
  try {
    await changeConnection(id, { ...changes, save_anyway: true })
  } catch (error) {
    toast((error as Error).message, { bad: true })
  }
}

// ---- its models ----

function Models({ connection }: { connection: Connection }) {
  const { id, models, options } = connection
  const [text, setText] = useState('')
  const [isLooking, setLooking] = useState(false)
  const [favourites, setFavourites] = useUi<string[]>('favourites', [])
  const [hidden, setHidden] = useUi<string[]>('hidden_models', [])
  const typed = (options.extra_models as string[] | undefined) ?? []
  const usable = models.filter(model => model.kind === 'chat')
  const found = text.trim() ? usable.filter(model => distance(`${nameOf(model)} ${model.id}`, text) !== null) : usable
  const look = async () => {
    setLooking(true)
    await lookAgain(id)
    setLooking(false)
  }
  return (
    <Section
      title="Models"
      action={
        <Button small busy={isLooking} onClick={() => void look()}>
          Look again
        </Button>
      }
    >
      {(usable.length > 12 || text) && <TextField label="Search models" hideLabel placeholder="Search models" value={text} onChange={setText} />}
      {!usable.length && <p className="section-note">This server does not say which models it has. Check the address, or add a model by its name.</p>}
      <Rows label="Models">
        {found.slice(0, SHOWN).map(model => {
          const key = keyOf({ connection_id: id, model_id: model.id })
          const isHidden = hidden.includes(key)
          const isLiked = favourites.includes(key)
          return (
            <Row key={model.id} item title={<span className={isHidden ? 'muted' : ''}>{nameOf(model)}</span>} note={aboutModel(model)}>
              {typed.includes(model.id) && (
                <Button small kind="quiet" onClick={() => void changeAtOnce(id, { options: { ...options, extra_models: typed.filter(one => one !== model.id) } })}>
                  Remove
                </Button>
              )}
              <IconButton icon="star" label="Favourite" className="liking" aria-pressed={isLiked} onClick={() => setFavourites(toggled(favourites, key))} />
              <IconButton
                icon={isHidden ? 'hidden' : 'eye'}
                label={isHidden ? 'Show in the list of models' : 'Hide from the list of models'}
                onClick={() => setHidden(toggled(hidden, key))}
              />
            </Row>
          )
        })}
      </Rows>
      {found.length > SHOWN && <p className="section-note">{found.length - SHOWN} more. Search to find them.</p>}
      {text.trim() && !found.length && <Nothing>No model is called that.</Nothing>}
      <AddModel onAdd={model => changeAtOnce(id, { options: { ...options, extra_models: [...typed, model] } })} />
    </Section>
  )
}

const toggled = (all: readonly string[], key: string) => (all.includes(key) ? all.filter(one => one !== key) : [...all, key])

/** `onAdd` says whether it worked. */
function AddModel({ onAdd }: { onAdd(id: string): Promise<boolean> }) {
  const [id, setId] = useState('')
  const add = async () => {
    if (await onAdd(id.trim())) setId('')
  }
  return (
    <form
      className="connect-line"
      onSubmit={event => {
        event.preventDefault()
        if (id.trim()) void add()
      }}
    >
      <TextField label="Add a model by its name" hideLabel code placeholder="Add a model by its name" value={id} onChange={setId} />
      <Button submit disabled={!id.trim()}>
        Add
      </Button>
    </form>
  )
}

/** "claude-sonnet-5-6 · 200k context · sees pictures · $3 / $15 per million tokens" */
export function aboutModel({ id, name, context, images, reasoning, price, size, loaded, ends }: ModelInfo): string {
  const facts = [
    name && name !== id && id,
    context && `${short(context)} context`,
    images && 'sees pictures',
    reasoning && 'thinks',
    size && bytes(size),
    loaded && 'loaded',
    price && (price.input || price.output ? `$${price.input} in, $${price.output} out per million tokens` : 'free'),
    ends && `ends ${ends}`,
  ]
  return facts.filter(Boolean).join(' · ')
}

// ---- headers ----

function HeadersDialog({ connection, onClose }: { connection: Connection; onClose(): void }) {
  const [text, setText] = useState('')
  const [problem, setProblem] = useState('')
  const { header_names } = connection
  const save = async () => {
    const headers = headersIn(text)
    if (!headers) return setProblem(HEADERS_WRONG)
    try {
      await changeConnection(connection.id, { headers, save_anyway: true })
      onClose()
    } catch (error) {
      setProblem((error as Error).message)
    }
  }
  return (
    <Dialog title="Headers" onClose={onClose}>
      <form
        className="form"
        onSubmit={event => {
          event.preventDefault()
          void save()
        }}
      >
        <TextField
          label="Sent with every request"
          lines={4}
          code
          placeholder={'X-Team: blue'}
          value={text}
          onChange={setText}
          problem={problem}
          hint={header_names.length ? `These replace ${header_names.join(', ')}.` : 'One per line.'}
          autoFocus
        />
        <div className="connect-end">
          <Button onClick={onClose}>Cancel</Button>
          <Button submit kind="primary">
            {text.trim() || !header_names.length ? 'Save' : 'Remove all'}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
