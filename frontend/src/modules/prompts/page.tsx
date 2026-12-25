import { call } from '../../api/client'
import { changed, useData } from '../../api/data'
import type { Prompt } from '../../api/types'
import { takeAway, useStaying } from '../../core/leaving'
import { Button } from '../../ui/button'
import { MenuButton } from '../../ui/menu'
import { Nothing, Page, Problem, Row, Rows } from '../../ui/page'
import { editing } from './dialogs'

export function PromptsPage() {
  const { data: all, error, again } = useData('GET /prompts')
  const data = useStaying(all)
  return (
    <Page
      title="Prompts"
      action={
        <Button kind="primary" onClick={() => editing.set({ name: '', content: '' })}>
          New prompt
        </Button>
      }
    >
      {error && !data && <Problem error={error} again={again} />}
      {data?.length === 0 && <Nothing>Text you use again and again. Type / in an empty message to get it.</Nothing>}
      {data && data.length > 0 && (
        <Rows label="Prompts">
          {data.map(prompt => (
            <Row
              key={prompt.id}
              item
              title={
                <button type="button" className="row-link" onClick={() => editing.set(prompt)}>
                  /{prompt.name}
                </button>
              }
              note={<span className="cut-block">{prompt.content.split('\n', 1)[0]}</span>}
            >
              <MenuButton
                label={`Menu of ${prompt.name}`}
                small
                align="end"
                items={() => [
                  { name: 'Edit', run: () => editing.set(prompt) },
                  { name: 'Make a copy', run: () => editing.set({ name: `${prompt.name}-2`, content: prompt.content }) },
                  'line',
                  { name: 'Delete', danger: true, run: () => remove(prompt) },
                ]}
              />
            </Row>
          ))}
        </Rows>
      )}
    </Page>
  )
}

function remove({ id, name }: Prompt): void {
  takeAway({
    ids: [id],
    words: `/${name} deleted.`,
    async remove() {
      await call('DELETE /prompts/{prompt_id}', { prompt_id: id })
      changed('/prompts')
    },
  })
}
