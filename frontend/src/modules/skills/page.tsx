import { useCallback, useEffect, useState } from 'react'
import { call, sentence, type ApiError } from '../../api/client'
import { changed, setData, useData } from '../../api/data'
import type { WholeSkill } from '../../api/schema'
import type { Skill } from '../../api/types'
import { many } from '../../core/format'
import { takeAway, useStaying } from '../../core/leaving'
import { toast } from '../../core/toasts'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { Switch, TextField } from '../../ui/fields'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows } from '../../ui/page'
import { pickFiles } from '../../ui/pick'
import { changesIn, useWayOut } from '../../ui/save-changes'

export function SkillsPage() {
  const { data: all, error, again } = useData('GET /skills')
  const data = useStaying(all)
  const [editing, setEditing] = useState<Skill | 'new' | null>(null)
  const [notes, setNotes] = useState<string[]>([])
  const bringIn = async () => {
    const [file] = await pickFiles({ accept: '.md,.zip,.skill' })
    if (!file) return
    const body = new FormData()
    body.set('file', file)
    try {
      const found = await call('POST /skills/import', { body })
      changed('/skills')
      setNotes(found.notes)
      toast(`${many(found.skills.length, 'skill')} added.`)
    } catch (failed) {
      setNotes([])
      toast(sentence(failed), { bad: true })
    }
  }
  return (
    <Page
      title="Skills"
      action={
        <div className="row-end">
          <Button onClick={() => void bringIn()}>Add from a file</Button>
          <Button kind="primary" onClick={() => setEditing('new')}>
            New skill
          </Button>
        </div>
      }
    >
      {notes.length > 0 && (
        <ul className="section-note" aria-label="About the last file">
          {notes.map(note => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      {error && !data && <Problem error={error} again={again} />}
      {data?.length === 0 && (
        <Nothing>Write one, or add a SKILL.md or a zip file of a skill made for another app.</Nothing>
      )}
      {data && data.length > 0 && (
        <Rows label="Skills">
          {data.map(skill => (
            <Row
              key={skill.id}
              item
              title={
                <button type="button" className="row-link" onClick={() => setEditing(skill)}>
                  {skill.name}
                </button>
              }
              note={skill.description}
            >
              <Switch label={`Use ${skill.name}`} on={skill.enabled} onChange={enabled => void change(skill, { enabled })} />
              <MenuButton
                label={`Menu of ${skill.name}`}
                small
                align="end"
                items={() => [{ name: 'Edit', run: () => setEditing(skill) }, 'line', { name: 'Delete', danger: true, run: () => remove(skill) }]}
              />
            </Row>
          ))}
        </Rows>
      )}
      {editing === 'new' && <Editor onClose={() => setEditing(null)} />}
      {editing && editing !== 'new' && <Existing id={editing.id} onClose={() => setEditing(null)} />}
    </Page>
  )
}

async function change(skill: Skill, changes: { enabled: boolean }): Promise<void> {
  setData('GET /skills', undefined, now => now.map(one => (one.id === skill.id ? { ...one, ...changes } : one)))
  try {
    await call('PATCH /skills/{skill_id}', { skill_id: skill.id, body: changes })
  } catch (error) {
    toast(sentence(error), { bad: true })
  }
  changed('/skills')
}

function remove({ id, name }: Skill): void {
  takeAway({
    ids: [id],
    words: `${name} deleted.`,
    async remove() {
      await call('DELETE /skills/{skill_id}', { skill_id: id })
      changed('/skills')
    },
  })
}

/**
 * The list does not have the instructions, because they can be long. They are asked for every time: useData would show
 * those of the last time first, and saving them would undo what was changed elsewhere.
 */
function Existing({ id, onClose }: { id: string; onClose(): void }) {
  const [{ skill, error }, setState] = useState<{ skill?: WholeSkill; error?: ApiError }>({})
  const load = useCallback(
    (signal?: AbortSignal) =>
      call('GET /skills/{skill_id}', { skill_id: id, signal }).then(
        loaded => setState({ skill: loaded }),
        (failed: ApiError) => signal?.aborted || setState({ error: failed }),
      ),
    [id],
  )
  useEffect(() => {
    const stop = new AbortController()
    void load(stop.signal)
    return () => stop.abort()
  }, [load])
  if (skill) return <Editor skill={skill} onClose={onClose} />
  return error && <Dialog title="Skill" onClose={onClose}><Problem error={error} again={() => void load()} /></Dialog>
}

function Editor({ skill, onClose }: { skill?: WholeSkill; onClose(): void }) {
  const [name, setName] = useState(skill?.name ?? '')
  const [description, setDescription] = useState(skill?.description ?? '')
  const [body, setBody] = useState(skill?.body ?? '')
  const [problem, setProblem] = useState('')
  const files = Object.keys(skill?.files ?? {})
  const before = { name: skill?.name ?? '', description: skill?.description ?? '', body: skill?.body ?? '' }
  const fields = { name: name.trim(), description, body }
  const { form, leave } = useWayOut(Object.keys(changesIn(before, fields)).length > 0, onClose)
  const save = async () => {
    try {
      if (skill) await call('PATCH /skills/{skill_id}', { skill_id: skill.id, body: changesIn(before, fields) })
      else await call('POST /skills', { body: fields })
      changed('/skills')
      onClose()
    } catch (error) {
      setProblem(sentence(error))
    }
  }
  return (
    <Dialog title={skill ? 'Edit skill' : 'New skill'} onClose={leave} wide>
      <form
        className="form"
        ref={form}
        onSubmit={event => {
          event.preventDefault()
          void save()
        }}
      >
        <TextField label="Name" code placeholder="release-notes" value={name} onChange={setName} autoFocus />
        <TextField
          label="When to use it"
          lines={2}
          placeholder="Writing release notes from a list of commits."
          hint="This is all a model sees before it decides to load the instructions."
          value={description}
          onChange={setDescription}
        />
        <TextField label="Instructions" lines={10} value={body} onChange={setBody} />
        {files.length > 0 && <p className="field-hint">Files that come with it: {files.join(', ')}</p>}
        {problem && <Problem error={problem} />}
        <div className="dialog-actions">
          <Button onClick={leave}>Cancel</Button>
          <Button submit kind="primary" disabled={!name.trim() || !description.trim() || !body.trim()}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
