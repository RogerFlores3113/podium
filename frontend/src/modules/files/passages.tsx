import type { ToolPart } from '../../api/types'
import { openFile } from '../../chat/files'

interface Passage {
  file_id: string
  file_name: string
  page: number | null
  text: string
}

/** What a search in the files brought up. */
export function Passages({ part }: { part: ToolPart }) {
  const passages = (part.data?.passages ?? []) as Passage[]
  if (!passages.length) return <p className="muted">{part.output}</p>
  return (
    <ol className="passages">
      {passages.map(({ file_id, file_name, page, text }, index) => (
        <li key={index}>
          <button type="button" className="row-link" onClick={() => openFile(file_id)}>
            {file_name}
          </button>
          {page && <span className="muted"> Page {page}</span>}
          <p>{text}</p>
        </li>
      ))}
    </ol>
  )
}
