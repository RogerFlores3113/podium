import { Rows, Section } from '../../ui/page'
import { SecretRow } from '../tools/secret'

export function PythonSettings() {
  return (
    <Section title="Python" note="Code runs on a separate computer at E2B, never on this one, together with the files that it names. It has no internet there, and is gone after each run.">
      <Rows>
        <SecretRow name="e2b" of="E2B" page="https://e2b.dev/dashboard?tab=keys" />
      </Rows>
    </Section>
  )
}
