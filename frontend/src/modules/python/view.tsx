import type { ToolPart } from '../../api/types'
import { Plain } from '../../chat/view/steps'
import { Lines } from '../../markdown/code'

/** The code, and what it printed. Pictures and files it made stand under the line, with those of every tool. */
export function PythonView({ part }: { part: ToolPart }) {
  const { input, output, progress, status, data } = part
  const used = (data?.used ?? []) as string[]
  return (
    <div className="tool">
      <div className="tool-text">
        <Lines code={{ text: String(input.code ?? ''), language: 'python', open: false }} />
      </div>
      {used.length > 0 && <p className="muted">Files it could use: {used.join(', ')}</p>}
      {status === 'running' && progress && <p className="muted">{progress}</p>}
      {output && <Plain name={status === 'error' ? 'What went wrong' : 'What came back'} text={output} />}
    </div>
  )
}
