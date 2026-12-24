import { useState } from 'react'
import { call, sentence } from '../../api/client'
import { changed } from '../../api/data'
import type { Prompt } from '../../api/types'
import type { Composer } from '../../core/module'
import { createOwn } from '../../core/me'
import { useStore } from '../../core/store'
import { Button } from '../../ui/button'
import { Dialog } from '../../ui/dialog'
import { TextField } from '../../ui/fields'
import { changesIn, useFormKeys, useWayOut } from '../../ui/save-changes'
import { filled, placesIn } from './placeholders'

type Draft = Pick<Prompt, 'name' | 'content'> & { id?: string }

/** The prompt that is written or changed right now. */
export const editing = createOwn<Draft | null>(null)
/** A prompt with places that have to be filled in before it goes into the message. */
const filling = createOwn<{ prompt: Prompt; composer: Composer } | null>(null)

/** Puts a prompt into the message box. What changes from time to time is asked for first. */
export function insert(prompt: Prompt, composer: Composer): void {
  if (placesIn(prompt.content).length) return filling.set({ prompt, composer })
  put(prompt.content, composer)
}

function put(text: string, composer: Composer): void {
  composer.write(text, 'all')
  composer.focus()
}

export function PromptDialogs() {
  const draft = useStore(editing)
  const open = useStore(filling)
  return (
    <>
      {draft && <Editor draft={draft} onClose={() => editing.set(null)} />}
      {open && <Places {...open} onClose={() => filling.set(null)} />}
    </>
  )
}

function Editor({ draft, onClose }: { draft: Draft; onClose(): void }) {
  const [name, setName] = useState(draft.name)
  const [content, setContent] = useState(draft.content)
  const [problem, setProblem] = useState('')
  const { form, leave } = useWayOut(name !== draft.name || content !== draft.content, onClose)
  const save = async () => {
    try {
      const body = { name: tidy(name), content }
      if (draft.id) await call('PATCH /prompts/{prompt_id}', { prompt_id: draft.id, body: changesIn({ name: draft.name, content: draft.content }, body) })
      else await call('POST /prompts', { body })
      changed('/prompts')
      onClose()
    } catch (error) {
      setProblem(sentence(error))
    }
  }
  return (
    <Dialog title={draft.id ? 'Edit prompt' : 'New prompt'} onClose={leave} wide>
      <form
        className="form"
        ref={form}
        onSubmit={event => {
          event.preventDefault()
          void save()
        }}
      >
        <TextField label="Name" code placeholder="summarise" hint={name && (tidy(name) ? `You get it with /${tidy(name)}` : 'It is typed after a slash, so it needs letters from a to z or digits.')} problem={problem} value={name} onChange={setName} autoFocus />
        <TextField
          label="Prompt"
          lines={10}
          placeholder="Summarise this in five sentences for {{reader}}."
          hint="Write {{reader}} where something changes from time to time. Podium asks for it."
          value={content}
          onChange={setContent}
        />
        <div className="dialog-actions">
          <Button onClick={leave}>Cancel</Button>
          <Button submit kind="primary" disabled={!tidy(name) || !content.trim()}>
            Save
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

/** Names are typed after a slash, so they are short and have no spaces. */
export function tidy(name: string): string {
  const plain = name.normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
  return plain.replace(/[^a-z0-9]+/g, '-').replace(/^-/, '').slice(0, 64).replace(/-$/, '')
}

function Places({ prompt, composer, onClose }: { prompt: Prompt; composer: Composer; onClose(): void }) {
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(placesIn(prompt.content).map(name => [name, ''])))
  const { form, leave } = useWayOut(Object.values(values).some(Boolean), onClose)
  useFormKeys(form, submitWithEnter)
  return (
    <Dialog title={prompt.name} onClose={leave}>
      <form
        className="form prompt-places"
        ref={form}
        onSubmit={event => {
          event.preventDefault()
          onClose()
          setTimeout(() => put(filled(prompt.content, values), composer)) // once the dialog is gone: until then it keeps the focus, and gets the text
        }}
      >
        {placesIn(prompt.content).map((name, index) => (
          <TextField key={name} label={name} lines={1} value={values[name]!} onChange={value => setValues(now => ({ ...now, [name]: value }))} autoFocus={index === 0} />
        ))}
        <div className="dialog-actions">
          <Button onClick={leave}>Cancel</Button>
          <Button submit kind="primary">
            Use prompt
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

/** The fields take several lines, for a text that is pasted. Enter still means that it is done, as in a message. */
function submitWithEnter(event: KeyboardEvent): void {
  if (event.key !== 'Enter' || event.shiftKey || !(event.target instanceof HTMLTextAreaElement)) return
  event.preventDefault()
  event.target.form?.requestSubmit()
}
