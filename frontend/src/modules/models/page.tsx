import { useState } from 'react'
import { call, sentence } from '../../api/client'
import { useData } from '../../api/data'
import type { Connection, ModelRef } from '../../api/types'
import { keyOf, offersOf } from '../../chat/models'
import { Link } from '../../core/router'
import { useMe } from '../../core/me'
import { changeSettings, useSettings } from '../../core/settings'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { Switch } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { AccessDialog } from './access'
import { ConnectDialog } from './connect'
import { aboutConnection, changeAtOnce, lookAgain, move, removeConnection } from './connections'
import { ModelField } from './field'

/** Settings, Models: who is connected, and which models do what. */
export function ModelsPage() {
  const { data: connections, error, again } = useData('GET /connections')
  const [isAdding, setAdding] = useState(false)
  const { connections: canConnect } = useMe().abilities
  return (
    <Page
      title="Models"
      action={
        canConnect && (
          <Button kind="primary" onClick={() => setAdding(true)}>
            Add provider
          </Button>
        )
      }
    >
      {error && !connections && <Problem error={error} again={again} />}
      {!canConnect && <Nothing>Sign in to an account to connect your own models.</Nothing>}
      {connections?.length === 0 && canConnect && <Nothing>No provider is connected yet.</Nothing>}
      {connections && connections.length > 0 && (
        <>
          <Rows label="Providers">
            {connections.map(connection => (
              <Provider key={connection.id} connection={connection} all={connections} canChange={canConnect} />
            ))}
          </Rows>
          <Defaults connections={connections} />
        </>
      )}
      {isAdding && <ConnectDialog onClose={() => setAdding(false)} />}
    </Page>
  )
}

function Provider({ connection, all, canChange }: { connection: Connection; all: readonly Connection[]; canChange: boolean }) {
  const [isChanging, setChanging] = useState(false)
  const { id, name, enabled, last_error } = connection
  const at = all.indexOf(connection)
  const needsKey = last_error?.kind === 'bad_key'
  const items = () => [
    { name: 'Look for new models', run: () => void lookAgain(id) },
    { name: 'Move up', disabled: at === 0, run: () => void move(all, id, -1) },
    { name: 'Move down', disabled: at === all.length - 1, run: () => void move(all, id, 1) },
    'line' as const,
    { name: 'Remove', danger: true, run: () => void removeConnection(connection) },
  ]
  return (
    <Row
      item
      title={canChange ? <Link to={`/settings/models/${id}`} className="row-link">{name}</Link> : name}
      note={last_error ? <span className="bad" title={last_error.detail || undefined}>{last_error.message}</span> : aboutConnection(connection)}
    >
      {canChange && (
        <>
          {needsKey && (
            <Button small onClick={() => setChanging(true)}>
              Change key
            </Button>
          )}
          <Switch label={`Use ${name}`} on={enabled} onChange={on => void changeAtOnce(id, { enabled: on })} />
          <MenuButton label={`More for ${name}`} align="end" items={items} />
        </>
      )}
      {isChanging && <AccessDialog connection={connection} onClose={() => setChanging(false)} />}
    </Row>
  )
}

function Defaults({ connections }: { connections: Connection[] }) {
  const { default_model, helper_model, embedding_model } = useSettings(settings => settings)
  const chat = offersOf(connections)
  const vectors = offersOf(connections, 'embedding')
  if (!chat.length) return null
  return (
    <Section title="Defaults">
      <Rows>
        <Row title="New chats use">
          <ModelField label="New chats use" value={default_model} usual="The model used last" offers={chat} onChange={ref => choose('default_model', ref)} />
        </Row>
        <Row title="Titles and memories use" note="Small jobs in the background. A quick and cheap model is enough.">
          <ModelField label="Titles and memories use" value={helper_model} usual="The model of the chat" offers={chat} onChange={ref => choose('helper_model', ref)} />
        </Row>
        {(vectors.length > 0 || embedding_model) && (
          <Row title="Search by meaning uses" note="Files and memories are also found by what they mean, not only by their words.">
            <ModelField
              label="Search by meaning uses"
              value={embedding_model}
              usual="Nothing"
              offers={vectors}
              onChange={ref => choose('embedding_model', ref)}
            />
          </Row>
        )}
      </Rows>
    </Section>
  )
}

function choose(name: 'default_model' | 'helper_model' | 'embedding_model', ref: ModelRef | null): void {
  void changeSettings({ [name]: ref })
  if (ref) void warmUp(ref)
}

/** A model on this computer takes a while to load, so it does that now and not with the first message. */
async function warmUp(ref: ModelRef): Promise<void> {
  try {
    await call('POST /connections/{connection_id}/load', { connection_id: ref.connection_id, body: { model_id: ref.model_id } })
  } catch (error) {
    toast(`${keyOf(ref).split('/').slice(1).join('/')} could not be loaded. ${sentence(error)}`, { bad: true })
  }
}
