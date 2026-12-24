import { useData } from '../../api/data'
import type { EngineOut } from '../../api/schema'
import { changeSettings, useSettings } from '../../core/settings'
import { Select } from '../../ui/fields'
import { Problem, Row, Rows, Section } from '../../ui/page'
import { SecretRow } from '../tools/secret'

/** On the page of the tools: who searches, and the key for it. */
export function SearchEngine() {
  const { data: engines, error, again } = useData('GET /search-engines')
  const chosen = useSettings(settings => settings.search_engine)
  const engine = engines?.find(({ id }) => id === chosen)
  return (
    <Section title="Web search">
      {error && !engines && <Problem error={error} again={again} />}
      {engines && (
        <Rows>
          <Row title="Search with" note={aboutEngine(chosen, engines)}>
            <Select
              label="Search with"
              value={chosen}
              options={[
                { value: 'auto', name: 'Whatever is best' },
                { value: 'provider', name: "The model's provider" },
                ...engines.map(({ id, name }) => ({ value: id, name })),
              ]}
              onChange={search_engine => void changeSettings({ search_engine })}
            />
          </Row>
          {engine && engine.needs !== 'nothing' && (
            <SecretRow key={engine.id} name={engine.id} of={engine.name} isAddress={engine.needs === 'address'} page={engine.key_url} />
          )}
        </Rows>
      )}
    </Section>
  )
}

/** What the choice means. It names who gets to know what is searched for. */
export function aboutEngine(chosen: string, engines: readonly EngineOut[]): string {
  if (chosen === 'provider') return 'OpenAI, Anthropic, Google and some others search by themselves. With other models there is no web search.'
  if (chosen !== 'auto') return engines.find(({ id }) => id === chosen)?.description ?? 'This engine does not exist any more.'
  // The server lists them in the order in which it prefers them.
  const first = engines.find(({ ready }) => ready)
  return `The model's provider where it searches well, otherwise ${first?.name ?? 'nobody'}.`
}
