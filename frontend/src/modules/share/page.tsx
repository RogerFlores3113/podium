import { useState } from 'react'
import { call, sentence } from '../../api/client'
import { changed, knownData, setData, useData } from '../../api/data'
import type { NewToken, SharingChanges, Sharing, TokenOut, Way } from '../../api/schema'
import { ago } from '../../core/format'
import { toast } from '../../core/toasts'
import { Lines } from '../../markdown/code'
import { Button } from '../../ui/button'
import { CopyButton } from '../../ui/copy'
import { askFor, confirm, Dialog } from '../../ui/dialog'
import { Segments, Select, Switch } from '../../ui/fields'
import { Page, Problem, Row, Rows, Section } from '../../ui/page'

/** Settings, Other apps: what they may do with Podium, and what to copy into each of them. */
export function SharePage() {
  const { data: sharing, error, again } = useData('GET /mcp/share')
  return (
    <Page title="Other apps">
      {error && !sharing && <Problem error={error} again={again} />}
      {sharing && (
        <>
          <Connect sharing={sharing} />
          <Section title="What they can do" note="The same for every app that is connected.">
            <Rows label="What other apps can do">
              {sharing.tools.map(({ name, title, about, enabled }) => (
                <Row key={name} item title={title} note={about}>
                  <Switch label={title} on={enabled} onChange={on => void change(now => ({ tools: withTool(now, name, on) }))} />
                </Row>
              ))}
            </Rows>
          </Section>
          <Section title="Address">
            <Rows>
              <Row title="Answer at an address" note={<code>{sharing.address}</code>}>
                <Switch label="Answer at an address" on={sharing.enabled} onChange={enabled => void change(() => ({ enabled }))} />
              </Row>
            </Rows>
          </Section>
          <Tokens isUsed={sharing.enabled} />
        </>
      )}
    </Page>
  )
}

const withTool = ({ tools }: Sharing, name: string, on: boolean) => tools.filter(tool => (tool.name === name ? on : tool.enabled)).map(tool => tool.name)

let saving: Promise<unknown> = Promise.resolve()

/** One after the other: the tools are sent as a whole, so each change has to build on the one before. */
function change(changes: (now: Sharing) => SharingChanges): Promise<boolean> {
  const save = saving.then(() => saveNow(changes))
  saving = save
  return save
}

async function saveNow(changes: (now: Sharing) => SharingChanges): Promise<boolean> {
  try {
    const saved = await call('PATCH /mcp/share', { body: changes(knownData('GET /mcp/share')!) })
    setData('GET /mcp/share', undefined, () => saved)
    changed('/mcp/share')
    return true
  } catch (error) {
    toast(sentence(error), { bad: true })
    return false
  }
}

const KINDS: Record<Way['kind'], string> = { program: 'As a program', address: 'By address' }

/** One app at a time: what to do there, and the text to do it with. */
function Connect({ sharing }: { sharing: Sharing }) {
  const { apps, enabled, placeholder } = sharing
  const [id, setId] = useState(apps[0]!.id)
  const [kind, setKind] = useState<Way['kind']>('program')
  const [made, setMade] = useState<Readonly<Record<string, NewToken>>>({})
  const { data: tokens } = useData('GET /tokens')
  const app = apps.find(one => one.id === id)!
  const way = app.ways.find(one => one.kind === kind) ?? app.ways[0]!
  const token = tokens?.some(one => one.id === made[id]?.id) ? made[id]!.token : null // it can be removed further down
  const needsToken = `${way.how}${way.text}`.includes(placeholder)
  const inPlace = (text: string) => (token ? text.replaceAll(placeholder, () => token) : text)

  const make = async () => {
    if (!enabled && !(await change(() => ({ enabled: true })))) return
    const one = await createToken(app.name)
    if (one) setMade(now => ({ ...now, [id]: one }))
  }

  return (
    <Section title="Connect an app">
      <div className="ways">
        <Select label="App" value={id} options={apps.map(one => ({ value: one.id, name: one.name }))} onChange={setId} />
        {app.ways.length > 1 && (
          <Segments<Way['kind']> label="How" value={way.kind} options={app.ways.map(one => ({ value: one.kind, name: KINDS[one.kind] }))} onChange={setKind} />
        )}
      </div>
      <p>{inPlace(way.how)}</p>
      <div className="code">
        <div className="code-head">
          <span>{way.format}</span>
          <div className="code-actions">
            <CopyButton small text={() => inPlace(way.text)} />
          </div>
        </div>
        <Lines code={{ text: inPlace(way.text), language: way.format === 'json' ? 'json' : 'bash', open: false }} />
      </div>
      {way.kind === 'program' && <p className="section-note">The app starts Podium by itself. It needs no token, and works while this window is closed.</p>}
      {needsToken && (
        <div className="ways">
          {token ? (
            <p className="section-note">
              {enabled ? 'The token is in the text. It is shown only now.' : 'The token is in the text, but Podium does not answer at its address. Switch that on below.'}
            </p>
          ) : (
            <>
              <Button onClick={() => void make()}>Create a token</Button>
              <span className="section-note">{enabled ? 'It takes the place of the placeholder.' : 'This also makes Podium answer at its address.'}</span>
            </>
          )}
        </div>
      )}
    </Section>
  )
}

async function createToken(name: string): Promise<NewToken | null> {
  try {
    const made = await call('POST /tokens', { body: { name } })
    setData('GET /tokens', undefined, now => [...now, made])
    changed('/tokens')
    return made
  } catch (error) {
    toast(sentence(error), { bad: true })
    return null
  }
}

/** The keys that open the address. */
function Tokens({ isUsed }: { isUsed: boolean }) {
  const { data: tokens } = useData('GET /tokens')
  const [made, setMade] = useState<NewToken | null>(null)
  const create = async () => {
    const name = await askFor({ title: 'New token', text: 'Name the app that gets it, so that you know later which one to remove.', action: 'Create', label: 'Name' })
    if (name) setMade(await createToken(name))
  }
  if (!tokens || (!isUsed && !tokens.length)) return null
  return (
    <Section
      title="Tokens"
      note={tokens.length ? undefined : 'Every app that uses the address needs one.'}
      action={
        <Button small onClick={() => void create()}>
          New token
        </Button>
      }
    >
      <Rows label="Tokens">
        {tokens.map(token => (
          <Row key={token.id} item title={token.name} note={`Ends in ${token.hint} · ${token.last_used_at ? `used ${ago(token.last_used_at)}` : 'not used yet'}`}>
            <Button small kind="quiet" onClick={() => void remove(token)}>
              Remove
            </Button>
          </Row>
        ))}
      </Rows>
      {made && (
        <Dialog title={made.name} onClose={() => setMade(null)} actions={<Button kind="primary" onClick={() => setMade(null)}>Done</Button>}>
          <p>Copy the token now. It is not shown again.</p>
          <p className="copy-line">
            <code>{made.token}</code>
            <CopyButton small text={() => made.token} />
          </p>
        </Dialog>
      )}
    </Section>
  )
}

async function remove({ id, name }: TokenOut): Promise<void> {
  if (!(await confirm({ title: `Remove the token for ${name}?`, text: 'The app can no longer reach Podium with it.', action: 'Remove', danger: true }))) return
  try {
    await call('DELETE /tokens/{token_id}', { token_id: id })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/tokens')
}
