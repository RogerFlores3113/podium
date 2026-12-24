import type { ToolPart } from '../../api/types'
import { Fold } from '../../chat/view/fold'
import { Links } from '../../chat/view/parts'
import { Plain } from '../../chat/view/steps'

/** What a search found. People want the pages first, and rarely what the model read about them. */
export function Results({ part }: { part: ToolPart }) {
  const { output, sources } = part
  if (!sources.length) return <p className="muted">{output ?? part.progress}</p>
  return (
    <>
      <Links items={sources} />
      {output && (
        <Fold title="What the model read">
          <Plain text={output} />
        </Fold>
      )}
    </>
  )
}
