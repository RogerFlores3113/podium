import { useState } from 'react'
import { call, sentence } from '../../api/client'
import { changed, setData, useData } from '../../api/data'
import type { Memory } from '../../api/types'
import { addressOf } from '../../chat/open'
import { ago, many } from '../../core/format'
import { takeAway, useStaying } from '../../core/leaving'
import { navigate } from '../../core/router'
import { changeSettings, useSettings } from '../../core/settings'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { confirm, Dialog } from '../../ui/dialog'
import { SelectField, Switch, TextField } from '../../ui/fields'
import { MenuButton, type MenuItem } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows, Section } from '../../ui/page'
import { changesIn, useWayOut } from '../../ui/save-changes'

const KINDS = [
  { value: 'fact', name: 'Fact' },
  { value: 'preference', name: 'Preference' },
  { value: 'context', name: 'What is going on' },
] as const
const kindName = (memory: Memory) => KINDS.find(kind => kind.value === memory.category)!.name
const MANY = 8
const SHOWN = 100

export function MemoryPage() {
  const { memory, memory_from_chats, past_chats } = useSettings(settings => settings)
  return (
    <Page title="Memory">
      <Rows>
        <Row title="Remember things about me" note="Models know what is listed below, and save something new when it is worth it.">
          <Switch label="Remember things about me" on={memory} onChange={on => void changeSettings({ memory: on })} />
        </Row>
        {memory && (
          <Row title="Learn from finished chats" note="The model for small jobs reads each chat once it is over. That costs a few tokens.">
            <Switch label="Learn from finished chats" on={memory_from_chats} onChange={on => void changeSettings({ memory_from_chats: on })} />
          </Row>
        )}
        <Row title="Look things up in earlier chats" note="Models can search them when you refer to something.">
          <Switch label="Look things up in earlier chats" on={past_chats} onChange={on => void changeSettings({ past_chats: on })} />
        </Row>
      </Rows>
      <Remembered />
    </Page>
  )
}

function Remembered() {
  const { data: all, error, again } = useData('GET /memories', {})
  const data = useStaying(all)
  const [text, setText] = useState('')
  const [editing, setEditing] = useState<Memory | 'new' | null>(null)
  if (error && !data) return <Problem error={error} again={again} />
  if (!data) return null
  const [waiting, kept] = [data.filter(memory => memory.waiting), data.filter(memory => !memory.waiting)]
  const words = text.toLowerCase().split(/\s+/)
  const found = kept.filter(memory => words.every(word => memory.content.toLowerCase().includes(word)))
  return (
    <>
      {waiting.length > 0 && (
        <Section title="Waiting for you" note="Other apps want these to be remembered. No model hears of them before you agree.">
          <Rows label="Waiting for you">
            {waiting.map(memory => (
              <Row key={memory.id} item title={<span className="plain-words">{memory.content}</span>} note={`From ${memory.origin || 'another app'} · ${ago(memory.created_at)}`}>
                <Button small onClick={() => void change(memory, { waiting: false })}>
                  Keep
                </Button>
                <Button small kind="quiet" onClick={() => remove(memory)}>
                  Delete
                </Button>
              </Row>
            ))}
          </Rows>
        </Section>
      )}
      <Section
        title="What is remembered"
        action={
          <Button small onClick={() => setEditing('new')}>
            Add
          </Button>
        }
      >
        {(kept.length > MANY || text) && <TextField label="Search memories" hideLabel placeholder={`Search ${many(kept.length, 'memory', 'memories')}`} value={text} onChange={setText} />}
        {found.length > 0 && (
          <Rows label="Memories">
            {found.slice(0, SHOWN).map(memory => (
              <Row key={memory.id} item title={<span className="plain-words">{memory.content}</span>} note={`${kindName(memory)} · ${ago(memory.updated_at)}`}>
                <MenuButton label="Memory" small align="end" items={() => itemsFor(memory, () => setEditing(memory))} />
              </Row>
            ))}
          </Rows>
        )}
        {found.length > SHOWN && <p className="section-note">{found.length - SHOWN} more. Search to find them.</p>}
        {!found.length && <Nothing>{kept.length ? 'Nothing with these words.' : 'Nothing yet. Tell a model to remember something, or add it here.'}</Nothing>}
      </Section>
      {kept.length > 1 && (
        <Section>
          <Button kind="danger" onClick={() => void removeAll(data.length)}>
            Delete all memories
          </Button>
        </Section>
      )}
      {editing && <Editor memory={editing === 'new' ? null : editing} onClose={() => setEditing(null)} />}
    </>
  )
}

function itemsFor(memory: Memory, edit: () => void): MenuItem[] {
  const { chat_id } = memory
  return [
    { name: 'Edit', run: edit },
    ...(chat_id ? [{ name: 'Open the chat it is from', run: () => navigate(addressOf(chat_id)) }] : []),
    'line',
    { name: 'Delete', danger: true, run: () => remove(memory) },
  ]
}

async function change(memory: Memory, changes: { content?: string; category?: Memory['category']; waiting?: false }): Promise<void> {
  try {
    const saved = await call('PATCH /memories/{memory_id}', { memory_id: memory.id, body: changes })
    setData('GET /memories', {}, now => now.map(one => (one.id === saved.id ? saved : one)))
    changed('/memories')
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
}

function remove({ id }: Memory): void {
  takeAway({
    ids: [id],
    words: 'Memory deleted.',
    async remove() {
      await call('DELETE /memories/{memory_id}', { memory_id: id })
      changed('/memories')
    },
  })
}

async function removeAll(count: number): Promise<void> {
  const text = `${many(count, 'memory', 'memories')} will be gone for good. Chats stay as they are.`
  if (!(await confirm({ title: 'Delete all memories?', text, action: 'Delete all', danger: true }))) return
  try {
    await call('DELETE /memories')
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/memories')
}

function Editor({ memory, onClose }: { memory: Memory | null; onClose(): void }) {
  const [content, setContent] = useState(memory?.content ?? '')
  const [category, setCategory] = useState<Memory['category']>(memory?.category ?? 'fact')
  const [problem, setProblem] = useState('')
  const { form, leave } = useWayOut(content !== (memory?.content ?? ''), onClose)
  const save = async () => {
    try {
      if (memory) await call('PATCH /memories/{memory_id}', { memory_id: memory.id, body: changesIn({ content: memory.content, category: memory.category }, { content, category }) })
      else await call('POST /memories', { body: { content, category } })
      changed('/memories')
      onClose()
    } catch (error) {
      setProblem(sentence(error))
    }
  }
  return (
    <Dialog title={memory ? 'Edit memory' : 'New memory'} onClose={leave}>
      <form
        className="form"
        ref={form}
        onSubmit={event => {
          event.preventDefault()
          void save()
        }}
      >
        <TextField label="What to remember" lines={3} placeholder="Works as a nurse in Berlin." value={content} onChange={setContent} problem={problem} autoFocus />
        <SelectField<Memory['category']> label="Kind" value={category} options={KINDS} onChange={setCategory} />
        <div className="dialog-actions">
          <Button onClick={leave}>Cancel</Button>
          <Button submit kind="primary" disabled={!content.trim()}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
