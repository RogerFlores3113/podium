import type { FileOut } from '../../api/schema'
import { fileAddress } from '../../chat/files'
import { endingOf } from './kinds'

/** What kind of file it is, at a glance: the picture itself, or the end of the name. */
export function Mark({ file: { id, name, kind } }: { file: FileOut }) {
  return (
    <span className="file-mark" aria-hidden>
      {kind === 'image' ? <img src={fileAddress(id)} alt="" loading="lazy" /> : endingOf(name).slice(0, 4)}
    </span>
  )
}
