import type { ToolPart } from '../../api/types'
import { Plain } from '../../chat/view/steps'

/** What the model asked for. The picture stands under the line, with the files of every tool. */
export function PictureView({ part }: { part: ToolPart }) {
  const { input, output, status } = part
  const { prompt, pictures } = input
  const from = Array.isArray(pictures) ? pictures.join(', ') : ''
  return (
    <div className="tool">
      <Plain name="What the model asked for" text={String(prompt ?? '')} />
      {from && <Plain name="Made from" text={from} />}
      {status === 'error' && <Plain name="What went wrong" text={output ?? ''} />}
    </div>
  )
}
